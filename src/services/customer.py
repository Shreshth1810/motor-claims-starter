"""The customer's own view: My claims and the claim tracker (no internal notes, AI internals or other claims)."""
from __future__ import annotations

from src.adapters import get_channels
from src.core import store, workflow
from src.core.config import rules_config
from src.services import evidence
from src.services.common import Actor, claim_for, require_role

# Customer-facing wording for each status.
CUSTOMER_TEXT = {
    "intimated": "We have your report and are verifying it.",
    "registered": "Your claim is registered. We are setting it up.",
    "evidence_pending": "Please upload the documents listed below.",
    "under_triage": "We are checking your cover and documents.",
    "in_review": "We are reviewing the damage photos and video.",
    "in_assessment": "We are reviewing the garage's estimate.",
    "scope_approved": "Repairs are approved. The garage will start work.",
    "repair_in_progress": "Your car is being repaired.",
    "assessed": "Repairs are done and the bill has been checked.",
    "in_adjudication": "We are approving the claim amount.",
    "payment_in_progress": "Payment to the garage is being processed.",
    "settled": "Payment is complete. We will close your claim shortly.",
    "closed": "Your claim is closed.",
    "rejected": "Your claim could not be accepted. See the message below.",
    "reopened": "We are reconsidering your claim.",
}


def my_claims(actor: Actor) -> list[dict]:
    require_role(actor, "customer")
    wf = workflow.get_workflow()
    policy_no = actor.linked.get("policy_no")
    return [{"id": c["id"], "claim_no": c.get("claim_no"), "status": c["status"], "status_label": wf.label(c["status"]),
             "loss_date": c["loss"]["date"], "vehicle": c["vehicle"]["reg_no"], "updated_at": c["updated_at"]}
            for c in store.list_claims() if (c.get("policy") or {}).get("policy_no") == policy_no]


def tracker(actor: Actor, claim_id: str) -> dict:
    require_role(actor, "customer")
    claim = claim_for(actor, claim_id)
    wf = workflow.get_workflow()
    current = wf.stage_index(claim["status"])
    upload_types = {k: v for k, v in rules_config()["document_uploads"].items() if "customer" in v["roles"]}
    return {
        "id": claim["id"], "claim_no": claim.get("claim_no"), "status": claim["status"],
        "status_label": wf.label(claim["status"]), "message": CUSTOMER_TEXT.get(claim["status"], ""),
        "stages": [{"name": s, "state": "done" if i < current else "current" if i == current else "todo"}
                   for i, s in enumerate(wf.stages)],
        "loss": claim["loss"], "vehicle": claim["vehicle"], "garage": claim["garage"],
        "checklist": evidence.checklist(claim),
        "documents": [{k: d.get(k) for k in ("id", "doc_type", "label", "filename", "verdict", "uploaded_at")}
                      for d in claim.get("documents", []) if d["uploaded_by"]["role"] == "customer"],
        "can_upload": any(claim["status"] in v["statuses"] for v in upload_types.values()),
        "upload_types": upload_types,
        "max_mb": rules_config()["uploads"]["max_mb"],
        "customer_share": (claim.get("scope") or {}).get("customer_share"),
        "payments": [{k: p.get(k) for k in ("payee_name", "amount", "status", "txn_ref")}
                     for p in claim.get("payments", [])],
        "messages": get_channels().messages_for(claim["id"]),
    }
