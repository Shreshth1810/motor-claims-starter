"""Accept or override an AI result. Who may decide each task comes from flow.yaml ai_decision_roles; the effect
on the claim is applied here. Damage findings are decided through review.submit_findings (the corrected parts
list), and the intake chat through intake.confirm."""
from __future__ import annotations

from src.core import store
from src.core.config import flow_config
from src.services import evidence
from src.services.common import Actor, Conflict, Forbidden, NotFound, ServiceError, claim_for, decide_ai, now_iso


def decide(actor: Actor, result_id: str, decision: str, note: str | None = None,
           corrected: dict | None = None) -> dict:
    result = store.get_ai_result(result_id)
    if result is None:
        raise NotFound(f"AI result {result_id} not found")
    if decision not in ("accepted", "overridden"):
        raise ServiceError("Decision must be accepted or overridden")
    roles = flow_config()["ai_decision_roles"].get(result["task"], [])
    if actor.role not in roles:
        raise Forbidden(f"Role {actor.role!r} may not decide {result['task']} results")
    if result["task"] in ("analyse_damage", "intake_chat"):
        raise Conflict("Decide this result through its own form (damage findings or the FNOL summary)")
    if result["decision"] is not None:
        raise Conflict("This AI result has already been decided")
    if decision == "overridden" and not (note or "").strip():
        raise ServiceError("Say why you are overriding the AI")
    if not result["claim_id"]:
        raise Conflict("This AI result is not linked to a claim")
    claim = claim_for(actor, result["claim_id"])
    if result["task"] == "check_document" and decision == "overridden":
        if (corrected or {}).get("verdict") not in ("pass", "fail"):
            raise ServiceError("Overriding a document check needs the corrected verdict (pass or fail)")

    decided = decide_ai(result_id, decision, actor, note)
    claim = store.get_claim(claim["id"])
    if result["task"] == "check_document":
        evidence.apply_decision(claim, decided, decision, (corrected or {}).get("verdict"))
    elif result["task"] == "score_risk":
        claim.setdefault("triage", {})["explanation_decision"] = {"decision": decision, "by": actor.name,
                                                                  "at": now_iso(), "note": note}
    elif result["task"] == "summarise_admissibility":
        claim.setdefault("adjudication", {})["summary_decision"] = {"decision": decision, "by": actor.name,
                                                                    "at": now_iso(), "note": note}
    store.save_claim(claim)
    return decided
