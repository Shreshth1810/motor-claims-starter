"""The five AI tasks. Every AI call goes through here.

Each task validates its input and output against a fixed schema (src/ai/schemas.py), loads its prompt from
src/ai/prompts/, stores an ai_results row (input references, output, confidence, reasons, model) and returns
the stored result. AI never changes a claim's status: a person accepts or overrides each result
(record_decision).
"""
from __future__ import annotations

import json
import secrets
from pathlib import Path

from pydantic import BaseModel

from src.ai.provider import LLMProvider, Part, get_provider
from src.ai.schemas import (
    TASKS, AdmissibilityInput, AnalyseDamageInput, CheckDocumentInput, IntakeChatInput, ScoreRiskInput,
)
from src.core import store, timeutil
from src.core.normalise import reg_key

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"


def load_prompt(task: str) -> str:
    return (PROMPT_DIR / f"{task}.md").read_text(encoding="utf-8")


def _coerce(model: type[BaseModel], value) -> BaseModel:
    return value if isinstance(value, model) else model.model_validate(value)


def _example_key(inp: BaseModel, claim_id: str | None) -> str | None:
    """The vehicle this call is about, as a key (MH02DN4521). Only the mock provider uses it, to pick the
    canned answers of a demo example."""
    vehicle_no = getattr(inp, "known_vehicle_no", None) or getattr(inp, "policy_vehicle_no", None)
    if not vehicle_no and claim_id:
        claim = store.get_claim(claim_id) or {}
        vehicle_no = (claim.get("vehicle") or {}).get("reg_no")
    return reg_key(vehicle_no) if vehicle_no else None


def _run(task: str, inp: BaseModel, claim_id: str | None, provider: LLMProvider | None,
         extra_output: dict | None = None, variant: str | None = None) -> dict:
    spec = TASKS[task]
    provider = provider or get_provider()
    files = getattr(inp, "files", []) or []
    payload = inp.model_dump(exclude={"files"})
    parts = [
        Part.of_text(f"Current date and time (IST): {timeutil.now():%Y-%m-%d %H:%M}"),
        Part.of_text("Task input (JSON):\n" + json.dumps(payload, ensure_ascii=False, indent=2)),
    ]
    for f in files:
        parts.append(Part.of_text(f"Attached file: {f.ref or Path(f.path).name} ({f.mime_type})"))
        parts.append(Part.of_file(f.path, f.mime_type))
    output = provider.generate_json(task, load_prompt(task), parts, spec["output"], variant=variant,
                                    example=_example_key(inp, claim_id))
    output = spec["output"].model_validate(output).model_dump()
    if extra_output:
        output.update(extra_output)
    result = {
        "id": f"AI-{secrets.token_hex(5).upper()}",
        "claim_id": claim_id,
        "task": task,
        "kind": spec["kind"],
        "stage": spec["stage"],
        "model": f"{provider.name}:{provider.model}",
        "input_refs": {"input": payload, "files": [f.ref or f.path for f in files]},
        "output": output,
        "confidence": output["confidence"],
        "reasons": output["reasons"],
        "created_at": timeutil.now_iso(),
    }
    return store.insert_ai_result(result)


def intake_chat(inp: IntakeChatInput | dict, claim_id: str | None = None,
                provider: LLMProvider | None = None) -> dict:
    """FNOL chat turn: next reply, extracted fields and a suggested claim type."""
    inp = _coerce(IntakeChatInput, inp)
    customer_turns = sum(1 for t in inp.turns if t.speaker == "customer")
    return _run("intake_chat", inp, claim_id, provider, variant="turn1" if customer_turns <= 1 else "complete")


def check_document(inp: CheckDocumentInput | dict, claim_id: str | None = None,
                   provider: LLMProvider | None = None) -> dict:
    """Document check: type, readability, quality and fields matched against the policy."""
    inp = _coerce(CheckDocumentInput, inp)
    return _run("check_document", inp, claim_id, provider, variant=inp.expected_doc_type)


def analyse_damage(inp: AnalyseDamageInput | dict, claim_id: str | None = None,
                   provider: LLMProvider | None = None) -> dict:
    """Damage vision on photos and video: parts, severity, repair or replace."""
    return _run("analyse_damage", _coerce(AnalyseDamageInput, inp), claim_id, provider)


def score_risk(inp: ScoreRiskInput | dict, claim_id: str | None = None,
               provider: LLMProvider | None = None) -> dict:
    """Explains the rules engine's risk score. The score and band in the stored output are always the rules
    engine's values, never the model's."""
    inp = _coerce(ScoreRiskInput, inp)
    return _run("score_risk", inp, claim_id, provider,
                extra_output={"score": inp.score, "band": inp.band, "score_source": "rules_engine"})


def summarise_admissibility(inp: AdmissibilityInput | dict, claim_id: str | None = None,
                            provider: LLMProvider | None = None) -> dict:
    """Policy-grounded admissibility summary for the handler. The handler decides."""
    return _run("summarise_admissibility", _coerce(AdmissibilityInput, inp), claim_id, provider)


def record_decision(result_id: str, decision: str, actor_role: str, actor_name: str,
                    note: str | None = None) -> dict:
    """A person accepts or overrides an AI result; the claim timeline gets an event."""
    result = store.decide_ai_result(result_id, decision, actor_name, note)
    if result.get("claim_id"):
        store.add_event(result["claim_id"], f"ai_{decision}", actor_role, actor_name,
                        detail={"ai_result_id": result_id, "task": result["task"], "note": note})
    return result
