"""AI provider interface with a Gemini provider (google-genai) and a mock provider that returns canned JSON.

The active provider comes from config/llm_providers.yaml (LLM_PROVIDER env var overrides it; tests force mock).
The API key is read from GEMINI_API_KEY (.env.local) and is never printed or logged.
"""
from __future__ import annotations

import io
import json
import os
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from pydantic import BaseModel

from src.core import timeutil
from src.core.config import llm_config, load_env

MOCK_DIR = Path(__file__).resolve().parent / "mock_outputs"



class ProviderError(RuntimeError):
    pass


@dataclass
class Part:
    """One piece of model input: text, or bytes of an image, video or PDF (with its path when it came from disk)."""
    text: str | None = None
    data: bytes | None = None
    mime_type: str | None = None
    path: str | None = None

    @classmethod
    def of_text(cls, text: str) -> "Part":
        return cls(text=text)

    @classmethod
    def of_file(cls, path: str | Path, mime_type: str) -> "Part":
        return cls(data=Path(path).read_bytes(), mime_type=mime_type, path=str(path))


class LLMProvider(ABC):
    name: str
    model: str

    @abstractmethod
    def generate_json(self, task: str, system_prompt: str, parts: list[Part], schema: type[BaseModel],
                      variant: str | None = None, example: str | None = None) -> dict:
        """Return a dict matching `schema`. `variant` and `example` (a vehicle key) only steer the mock
        provider's canned answers; a live model ignores them."""

    @abstractmethod
    def generate_text(self, prompt: str) -> str:
        """Plain text reply (used by the connectivity check)."""


_PLACEHOLDER = re.compile(r"\{\{(loss_date|loss_time|date([+-]\d+))\}\}")


def fill_placeholders(text: str) -> str:
    """{{loss_date}} / {{loss_time}}: two hours before now. {{date+N}} / {{date-N}}: today plus or minus N days."""
    now = timeutil.now()
    loss = now - timedelta(hours=2)

    def repl(m: re.Match) -> str:
        if m.group(1) == "loss_date":
            return loss.date().isoformat()
        if m.group(1) == "loss_time":
            return loss.strftime("%H:%M")
        return (now.date() + timedelta(days=int(m.group(2)))).isoformat()
    return _PLACEHOLDER.sub(repl, text)


class MockProvider(LLMProvider):
    name = "mock"

    def __init__(self, model: str = "mock-canned-v1"):
        self.model = model

    def generate_json(self, task, system_prompt, parts, schema, variant=None, example=None) -> dict:
        """Canned answer, most specific first: mock_outputs/examples/<example>/<task>-<variant>.json,
        examples/<example>/<task>.json, <task>/<variant>.json, then <task>.json. `example` is the vehicle key
        of a demo example (see data/samples/examples.yaml). Date placeholders are filled relative to now,
        so canned answers never go stale."""
        candidates = []
        if example:
            ex = MOCK_DIR / "examples" / example
            candidates += ([ex / f"{task}-{variant}.json"] if variant else []) + [ex / f"{task}.json"]
        candidates += ([MOCK_DIR / task / f"{variant}.json"] if variant else []) + [MOCK_DIR / f"{task}.json"]
        path = next((p for p in candidates if p.exists()), None)
        if path is None:
            raise ProviderError(f"No canned output for task {task!r}")
        data = json.loads(fill_placeholders(path.read_text(encoding="utf-8")))
        return schema.model_validate(data).model_dump()

    def generate_text(self, prompt: str) -> str:
        return "Mock provider: no live model was called."


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, cfg: dict):
        load_env()
        key_env = cfg.get("api_key_env", "GEMINI_API_KEY")
        api_key = os.environ.get(key_env, "").strip()
        if not api_key:
            raise ProviderError(f"{key_env} is empty. Put your Gemini API key in .env.local (see .env.example).")
        model = (cfg.get("model") or "").strip()
        if not model:
            raise ProviderError(
                "GEMINI_MODEL is empty. Set GEMINI_MODEL in .env.local to the Gemini model id you want to use."
            )
        self.model = model
        self.temperature = cfg.get("temperature", 0.2)
        self.max_output_tokens = cfg.get("max_output_tokens", 4096)
        self._configure_media(cfg)
        self._secret = api_key
        from google import genai          # imported lazily: tests and the mock provider never need it
        self._client = genai.Client(api_key=api_key)

    def _safe(self, text: str) -> str:
        """Strip the API key from any error text before it is raised, printed or logged."""
        return str(text).replace(self._secret, "***") if self._secret else str(text)

    @staticmethod
    def _finish_reason(response) -> str:
        try:
            return str(response.candidates[0].finish_reason)
        except (AttributeError, IndexError, TypeError):
            return "unknown"

    def _configure_media(self, cfg: dict) -> None:
        """Media limits from llm_providers.yaml: inline up to inline_limit_mb in total, else the Files API."""
        self.inline_limit_bytes = int(float(cfg.get("inline_limit_mb", 18)) * 1024 * 1024)
        self.file_ready_timeout_s = float(cfg.get("file_ready_timeout_s", 180))
        self.file_poll_s = float(cfg.get("file_poll_s", 2))

    @staticmethod
    def _state(file) -> str:
        state = getattr(file, "state", None)
        return str(getattr(state, "value", state) or "ACTIVE").upper()

    def _upload(self, p: Part, uploaded: list[str]):
        """Upload one file to the Gemini Files API and wait until it is ready (videos are processed first).
        The name is recorded as soon as the upload succeeds, so the file is deleted even if processing fails."""
        source = p.path if p.path else io.BytesIO(p.data or b"")
        file = self._client.files.upload(file=source, config={"mime_type": p.mime_type})
        uploaded.append(file.name)
        deadline = time.monotonic() + self.file_ready_timeout_s
        while self._state(file) == "PROCESSING":
            if time.monotonic() > deadline:
                raise ProviderError(f"Gemini was still processing an uploaded {p.mime_type} file after "
                                    f"{self.file_ready_timeout_s:.0f} s")
            time.sleep(self.file_poll_s)
            file = self._client.files.get(name=file.name)
        if self._state(file) != "ACTIVE":
            raise ProviderError(f"Gemini could not process an uploaded {p.mime_type} file (state {self._state(file)})")
        return file

    def _contents(self, parts: list[Part], uploaded: list[str]):
        """Build the request. Media goes inline when the total is small; otherwise every media part goes
        through the Files API. Names of uploaded files are appended to `uploaded` so they can be deleted."""
        from google.genai import types
        total = sum(len(p.data) for p in parts if p.data)
        use_files = total > self.inline_limit_bytes
        out = []
        for p in parts:
            if p.data is None:
                out.append(types.Part.from_text(text=p.text or ""))
            elif use_files:
                file = self._upload(p, uploaded)
                out.append(types.Part.from_uri(file_uri=file.uri, mime_type=file.mime_type or p.mime_type))
            else:
                out.append(types.Part.from_bytes(data=p.data, mime_type=p.mime_type))
        return out

    def _delete_uploaded(self, names: list[str]) -> None:
        """Remove uploaded files straight away (Gemini would delete them after 48 hours anyway)."""
        for name in names:
            try:
                self._client.files.delete(name=name)
            except Exception:  # a failed clean-up must not hide the answer or the real error
                pass

    def generate_json(self, task, system_prompt, parts, schema, variant=None, example=None) -> dict:
        from google.genai import types
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=self.temperature,
            max_output_tokens=self.max_output_tokens,
            response_mime_type="application/json",
            response_schema=schema,
        )
        uploaded: list[str] = []
        try:
            response = self._client.models.generate_content(
                model=self.model, contents=self._contents(parts, uploaded), config=config)
        except ProviderError:
            raise
        except Exception as exc:  # the SDK raises several error types; never include request details
            raise ProviderError(self._safe(f"Gemini call failed for {task}: {type(exc).__name__}: {exc}")) from None
        finally:
            self._delete_uploaded(uploaded)
        text = response.text or ""
        if not text.strip():
            raise ProviderError(f"Gemini returned no text for {task} (finish reason: {self._finish_reason(response)})")
        try:
            return schema.model_validate_json(text).model_dump()
        except Exception as exc:
            raise ProviderError(self._safe(
                f"Gemini returned output that does not match the {task} schema: {exc}")) from None

    def generate_text(self, prompt: str) -> str:
        from google.genai import types
        try:
            response = self._client.models.generate_content(
                model=self.model, contents=prompt,
                config=types.GenerateContentConfig(temperature=self.temperature,
                                                   max_output_tokens=self.max_output_tokens),
            )
        except Exception as exc:
            raise ProviderError(self._safe(f"Gemini call failed: {type(exc).__name__}: {exc}")) from None
        text = (response.text or "").strip()
        if not text:
            raise ProviderError(f"Gemini returned no text (finish reason: {self._finish_reason(response)})")
        return text


def get_provider(name: str | None = None) -> LLMProvider:
    cfg = llm_config()
    name = (name or cfg.get("active_provider") or "mock").strip()
    if name not in cfg["providers"]:
        raise ProviderError(f"Unknown AI provider {name!r} in llm_providers.yaml")
    pcfg = cfg["providers"][name]
    if name == "mock":
        return MockProvider(pcfg.get("model", "mock-canned-v1"))
    if name == "gemini":
        return GeminiProvider(pcfg)
    raise ProviderError(f"No implementation for provider {name!r}")
