"""Closure: settlement notice to the customer, CMS closed, NCB reset in PAS, claim closed."""
from __future__ import annotations

from src.adapters import get_channels, get_cms, get_pas
from src.core import rules, store
from src.services.common import Actor, claim_for, move, now_iso, require_role, require_status


def close(actor: Actor, claim_id: str) -> dict:
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    require_status(claim, "settled")
    paid = [p for p in claim.get("payments", []) if p["status"] == "settled"]
    total = sum(p["amount"] for p in paid)
    refs = ", ".join(p["txn_ref"] for p in paid)
    message = get_channels().send(
        claim_id=claim_id, to_name=claim["reporter"]["name"], to_mobile=claim["reporter"].get("mobile") or "",
        channel="app", subject=f"Claim {claim['claim_no']} settled",
        body=(f"Dear {claim['policy']['holder_name']}, your claim {claim['claim_no']} has been settled. "
              f"Rs {total:,.2f} was paid to {claim['garage']['name']} for the repair of "
              f"{claim['vehicle']['reg_no']} (payment reference {refs}). Your share was "
              f"Rs {claim['assessment']['customer_share']:,.2f} (depreciation, GST on it and the deductible). "
              f"If you disagree with the settlement you can raise a grievance within 30 days."),
    )
    get_cms().update_status(claim["claim_no"], "closed")
    ncb_from = claim["policy"]["ncb_pct"]
    ncb_to = rules.next_ncb(ncb_from, had_od_claim=claim["claim_type"] == "od")
    get_pas().update_ncb(claim["policy"]["policy_no"], ncb_to)
    claim["closure"] = {"notice_id": message["id"], "notice_sent_at": message["sent_at"], "cms_status": "closed",
                        "ncb_from": ncb_from, "ncb_to": ncb_to, "closed_by": actor.name, "closed_at": now_iso()}
    store.save_claim(claim)
    return move(claim_id, "closed", actor, {"notice": message["id"], "ncb_to": ncb_to})
