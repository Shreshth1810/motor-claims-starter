"""AI provider interface with a Gemini provider (google-genai) and a mock provider that returns canned JSON.

The active provider comes from config/llm_providers.yaml (LLM_PROVIDER env var overrides it; tests force mock).
The API key is read from GEMINI_API_KEY (.env.local) and is never printed or logged.
"""
from __future__ import annotations

import json
import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from pydantic import BaseModel

from src.core import timeutil
from src.core.config import llm_config, load_env

MOCK_DIR = Path(__file__).resolve().parent / "mock_outputs"

# Inline request limit for Gemini is about 20 MB; larger media needs the Files API (later case).
MAX_INLINE_BYTES = 18 * 1024 * 1024


class ProviderError(RuntimeError):
    pass


@dataclass
class Part:
    """One piece of model input: text, or bytes of an image, video or PDF."""
    text: str | None = None
    data: bytes | None = None
    mime_type: str | None = None

    @classmethod
    def of_text(cls, text: str) -> "Part":
        return cls(text=text)

    @classmethod
    def of_file(cls, path: str | Path, mime_type: str) -> "Part":
        return cls(data=Path(path).read_bytes(), mime_type=mime_type)


class LLMProvider(ABC):
    name: str
    model: str

    @abstractmethod
    def generate_json(self, task: str, system_prompt: str, parts: list[Part], schema: type[BaseModel],
                      variant: str | None = None) -> dict:
        """Return a dict matching `schema`. `variant` only steers the mock provider's canned answers."""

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

    def generate_json(self, task, system_prompt, parts, schema, variant=None) -> dict:
        """Canned answer from mock_outputs/<task>/<variant>.json, else mock_outputs/<task>.json.
        Date placeholders are filled relative to now, so canned answers never go stale."""
        candidates = ([MOCK_DIR / task / f"{variant}.json"] if variant else []) + [MOCK_DIR / f"{task}.json"]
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

    def _contents(self, parts: list[Part]):
        from google.genai import types
        total = sum(len(p.data) for p in parts if p.data)
        if total > MAX_INLINE_BYTES:
            raise ProviderError(f"Media is {total // (1024 * 1024)} MB; inline requests are limited to about 20 MB")
        out = []
        for p in parts:
            if p.data is not None:
                out.append(types.Part.from_bytes(data=p.data, mime_type=p.mime_type))
            else:
                out.append(types.Part.from_text(text=p.text or ""))
        return out

    def generate_json(self, task, system_prompt, parts, schema, variant=None) -> dict:
        from google.genai import types
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=self.temperature,
            max_output_tokens=self.max_output_tokens,
            response_mime_type="application/json",
            response_schema=schema,
        )
        try:
            response = self._client.models.generate_content(
                model=self.model, contents=self._contents(parts), config=config)
        except Exception as exc:  # the SDK raises several error types; never include request details
            raise ProviderError(self._safe(f"Gemini call failed for {task}: {type(exc).__name__}: {exc}")) from None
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
