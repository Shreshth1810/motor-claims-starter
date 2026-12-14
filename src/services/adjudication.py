"""Adjudication: the AI admissibility summary, then the handler's decision within their authority limit (Gate 2)."""
from __future__ import annotations

from src.ai import tasks
from src.core import rules, store
from src.core.config import load_yaml
from src.services.common import (
    Actor, Conflict, ServiceError, claim_for, move, now_iso, require_decided, require_role, require_status,
)


def send(actor: Actor, claim_id: str) -> dict:
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    require_status(claim, "assessed")
    return move(claim_id, "in_adjudication", actor, {"assessed_net": claim["assessment"]["assessed_net"]})


def summary(actor: Actor, claim_id: str) -> dict:
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    require_status(claim, "in_adjudication")
    calc = claim["assessment"]["calc"]
    wording = load_yaml("policy_wording.yaml")
    findings = [f"{f['part']}: {f['action']}" for f in (claim.get("review") or {}).get("findings", [])]
    findings.append(f"Driver's licence valid on the loss date: {claim['driver'].get('dl_valid')}")
    findings.append(f"Risk band from triage: {claim.get('risk_band')}")
    result = tasks.summarise_admissibility({
        "claim_summary": f"{claim['claim_no']}: {claim['loss']['description']} on {claim['loss']['date']} at "
                         f"{claim['loss']['location']}. {claim['vehicle']['make']} {claim['vehicle']['model']}, "
                         f"{claim['vehicle']['engine_cc']} cc. Cashless repair at {claim['garage']['name']}.",
        "claim_type": claim["claim_type"],
        "assessed_amount": claim["assessment"]["assessed_net"],
        "deductions": [
            {"name": "Gross invoice incl. GST", "value": str(calc["gross_total"])},
            {"name": "Depreciation on parts", "value": str(calc["depreciation"])},
            {"name": "GST on depreciation", "value": str(calc["gst_on_depreciation"])},
            {"name": "Compulsory deductible", "value": str(calc["standard_deductible"])},
            {"name": "Voluntary deductible", "value": str(calc["voluntary_deductible"])},
        ],
        "policy_clauses": [{"name": f"{c['id']} {c['title']}", "value": c["text"]} for c in wording["clauses"]],
        "findings": findings,
    }, claim_id=claim_id)
    claim = store.get_claim(claim_id)
    claim.setdefault("adjudication", {}).update(ai_result_id=result["id"], summary_requested_by=actor.name)
    store.save_claim(claim)
    return result


def decide(actor: Actor, claim_id: str, outcome: str, note: str | None = None) -> dict:
    """Gate 2: the handler approves within their authority. Partial approval, rejection and escalation are later
    cases (8, 4 and 9)."""
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    require_status(claim, "in_adjudication")
    ai = require_decided((claim.get("adjudication") or {}).get("ai_result_id"), "admissibility summary")
    if outcome != "approve":
        raise Conflict("Only approval is built so far (partial approval is Case 8, rejection Case 4)")
    amount = claim["assessment"]["assessed_net"]
    level = actor.user.get("authority_level")
    if not level:
        raise ServiceError(f"{actor.name} has no approval authority")
    required = rules.authority_level(amount)
    if not rules.can_approve(level, amount):
        raise Conflict(f"Rs {amount:,.2f} needs {required.replace('_', ' ')} authority; escalation is Case 9")
    claim["decision"] = {
        "outcome": "approve", "amount": amount, "handler": actor.name, "authority_level": level,
        "authority_required": required, "ai_result_id": ai["id"], "ai_decision": ai["decision"],
        "reasons": [note] if note else ["Admissible: covered peril, policy in force, documents verified"],
        "rules_applied": ["policy_in_force", "dl_valid_on_loss_date", "parts_depreciation", "gst",
                          "standard_deductible", "authority_limit"],
        "decided_at": now_iso(),
    }
    store.save_claim(claim)
    return move(claim_id, "payment_in_progress", actor, {"gate": 2, "amount": amount, "authority_level": level})
