"""Demo housekeeping: take a practice claim you no longer want off every list. Claims operations only.

This is not part of the claim journey and does not delete anything: the claim, its status and its append-only
audit trail stay in the database. The claim is marked `removed` and store.list_claims leaves it out, so it no
longer shows in work queues, the claims list, the garage's jobs, the customer's claims or the Next step guide.
"""
from __future__ import annotations

from src.core import store
from src.services.common import Actor, Conflict, event, load_claim, now_iso, require_role


def remove_claim(actor: Actor, claim_id: str) -> dict:
    require_role(actor, "claims_ops")
    claim = load_claim(claim_id)
    if claim.get("removed"):
        raise Conflict(f"Claim {claim.get('claim_no') or claim_id} is already removed from the lists")
    claim["removed"] = {"by": actor.name, "at": now_iso()}
    store.save_claim(claim)
    event(claim_id, "removed_from_lists", actor, {"reason": "practice claim removed by claims operations"})
    return {"removed": claim_id, "claim_no": claim.get("claim_no")}
