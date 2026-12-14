"""Registration: claims ops verifies the customer's documents (accepts or overrides each AI check), finds the
policy in mock PAS, checks cover dates and duplicates, creates the claim in mock CMS (claim number) and starts
the SLA clock. The garage is brought in after this, for the estimate."""
from __future__ import annotations

from datetime import date

from src.adapters import get_cms, get_pas
from src.core import rules, store
from src.core.normalise import reg_key
from src.services import evidence
from src.services.common import (
    Actor, Conflict, NotFound, ServiceError, claim_for, event, loss_date, move, now_iso, require_role,
    require_status,
)


def duplicates(claim: dict) -> list[str]:
    """Other open claims on the same vehicle and loss date."""
    key = reg_key(claim["vehicle"]["reg_no"])
    return [c.get("claim_no") or c["id"] for c in store.list_claims()
            if c["id"] != claim["id"] and c["status"] not in ("rejected", "closed")
            and reg_key((c.get("vehicle") or {}).get("reg_no", "")) == key
            and (c.get("loss") or {}).get("date") == claim["loss"]["date"]]


def preview(claim: dict, by: str = "vehicle_no", value: str | None = None) -> dict:
    """What registration would find: the PAS policy, the cover-date check and any duplicates."""
    if by not in ("vehicle_no", "mobile", "policy_no"):
        raise ServiceError("Look up by vehicle_no, mobile or policy_no")
    value = value or {"vehicle_no": claim["vehicle"]["reg_no"], "mobile": claim["policy"]["mobile"],
                      "policy_no": claim["policy"]["policy_no"]}[by]
    policy = get_pas().find_policy(**{by: value})
    in_force = None
    if policy:
        in_force = rules.policy_in_force(loss_date(claim), date.fromisoformat(policy["start_date"]),
                                         date.fromisoformat(policy["end_date"]))
    return {"by": by, "value": value, "policy": policy, "in_force": in_force, "duplicates": duplicates(claim),
            "matches_claim": bool(policy) and policy["policy_no"] == claim["policy"]["policy_no"]}


def register(actor: Actor, claim_id: str, by: str = "vehicle_no", value: str | None = None) -> dict:
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    require_status(claim, "registered")
    ready, gaps = evidence.customer_documents_ready(claim)
    if not ready:
        raise Conflict("Verify the customer's documents first: " + "; ".join(gaps))
    found = preview(claim, by, value)
    if found["policy"] is None:
        raise NotFound(f"No policy in PAS for {by} {found['value']}")
    if not found["matches_claim"]:
        raise Conflict("The policy found is not the one on this claim")
    if not found["in_force"]:
        raise Conflict("Policy not in force on the loss date (rejection is handled from Case 4)")
    if found["duplicates"]:
        raise Conflict(f"Possible duplicate of {', '.join(found['duplicates'])}")
    claim_no = get_cms().create_claim(claim_id=claim_id, policy_no=claim["policy"]["policy_no"],
                                      vehicle_no=claim["vehicle"]["reg_no"], claim_type=claim["claim_type"],
                                      loss_datetime=claim["loss"]["at"])
    claim["claim_no"] = claim_no
    claim["owner"] = actor.name
    claim.setdefault("sla", {})["started_at"] = now_iso()
    claim["registration"] = {"by": actor.name, "at": now_iso(), "lookup": {"by": by, "value": found["value"]},
                             "in_force": True, "duplicates": []}
    store.save_claim(claim)
    event(claim_id, "registered_in_cms", actor, {"claim_no": claim_no})
    return move(claim_id, "evidence_pending", actor, {"claim_no": claim_no, "sla_clock": "started"})
