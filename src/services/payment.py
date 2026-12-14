"""Claim payment (child map): ops prepares, finance verifies, authorises within limits and issues through the
bank adapter; the bank settles; finance reconciles. Payment sub-statuses and roles come from flow.yaml
payment_flow. When every payment has settled and been reconciled, the system moves the claim to Settled."""
from __future__ import annotations

from src.adapters import get_bank
from src.core import store, workflow
from src.core.config import flow_config
from src.services.common import (
    Actor, Conflict, Forbidden, NotFound, ServiceError, claim_for, event, now_iso, require_role, require_status,
)

LIVE = ("prepared", "verified", "authorised", "issued", "pending", "settled")


def _flow() -> dict:
    return flow_config()["payment_flow"]


def _find(claim: dict, payment_id: str) -> dict:
    for p in claim.get("payments", []):
        if p["id"] == payment_id:
            return p
    raise NotFound(f"Payment {payment_id} not found on this claim")


def _move(claim: dict, payment: dict, to: str, actor: Actor, detail: dict | None = None) -> None:
    allowed = [t for t in _flow()["transitions"] if t["from"] == payment["status"] and t["to"] == to]
    if not allowed:
        raise Conflict(f"Payment is {payment['status']}; it cannot move to {to}")
    if actor.role not in allowed[0]["roles"]:
        raise Forbidden(f"Role {actor.role!r} may not move a payment to {to}")
    payment["history"].append({"from": payment["status"], "to": to, "by": actor.name, "role": actor.role,
                               "at": now_iso(), **(detail or {})})
    payment["status"] = to
    event(claim["id"], f"payment_{to}", actor, {"payment_id": payment["id"], "amount": payment["amount"], **(detail or {})})


def _load(actor: Actor, claim_id: str, payment_id: str, status: str) -> tuple[dict, dict]:
    claim = claim_for(actor, claim_id)
    require_status(claim, "payment_in_progress")
    payment = _find(claim, payment_id)
    if payment["status"] != status:
        raise Conflict(f"Payment is {payment['status']}, not {status}")
    return claim, payment


def prepare(actor: Actor, claim_id: str) -> dict:
    """Ops prepares the payment request: approved net amount to the network garage (cashless)."""
    require_role(actor, *_flow()["prepare_roles"])
    claim = claim_for(actor, claim_id)
    require_status(claim, "payment_in_progress")
    if any(p["status"] in LIVE for p in claim.get("payments", [])):
        raise Conflict("A payment is already in progress for this claim")
    garage = store.get_row("garages", claim["garage"]["id"])
    n = len(claim.get("payments", [])) + 1
    payment = {
        "id": f"PAY-{claim['claim_no'][-6:]}-{n}", "payee_type": "garage", "payee_id": garage["id"],
        "payee_name": garage["bank"]["account_name"], "account_no": garage["bank"]["account_no"],
        "ifsc": garage["bank"]["ifsc"], "amount": claim["decision"]["amount"], "status": _flow()["initial"],
        "prepared_by": actor.name, "prepared_at": now_iso(), "checks": {}, "reconciled": False,
        "history": [{"from": None, "to": "prepared", "by": actor.name, "role": actor.role, "at": now_iso()}],
    }
    claim.setdefault("payments", []).append(payment)
    store.save_claim(claim)
    event(claim_id, "payment_prepared", actor, {"payment_id": payment["id"], "amount": payment["amount"],
                                                "payee": payment["payee_name"]})
    return payment


def verify(actor: Actor, claim_id: str, payment_id: str) -> dict:
    claim, payment = _load(actor, claim_id, payment_id, "prepared")
    if actor.name == payment["prepared_by"]:
        raise Forbidden("Maker-checker: the person who prepared a payment cannot verify it")
    garage = store.get_row("garages", payment["payee_id"])
    others = [p for p in claim["payments"] if p["id"] != payment_id and p["status"] in LIVE
              and p["payee_id"] == payment["payee_id"]]
    checks = {
        "entitlement": payment["amount"] == claim["decision"]["amount"],
        "payee_is_claim_garage": payment["payee_id"] == claim["garage"]["id"],
        "bank_details_match": (payment["account_no"], payment["ifsc"]) == (garage["bank"]["account_no"], garage["bank"]["ifsc"]),
        "no_duplicate": not others,
    }
    failed = [k for k, ok in checks.items() if not ok]
    if failed:
        raise Conflict(f"Verification failed: {', '.join(failed)}")
    payment["checks"] = checks
    payment["verified_by"] = actor.name
    _move(claim, payment, "verified", actor, {"checks": "entitlement, payee, bank details, duplicates"})
    store.save_claim(claim)
    return payment


def authorise(actor: Actor, claim_id: str, payment_id: str) -> dict:
    claim, payment = _load(actor, claim_id, payment_id, "verified")
    limit = actor.user.get("authority_limit")
    if limit is not None and payment["amount"] > limit:
        raise Conflict(f"Above your limit of Rs {limit:,}; a second approver is needed (Case 9)")
    payment["authorised_by"] = actor.name
    _move(claim, payment, "authorised", actor, {"limit": limit})
    store.save_claim(claim)
    return payment


def issue(actor: Actor, claim_id: str, payment_id: str) -> dict:
    claim, payment = _load(actor, claim_id, payment_id, "authorised")
    bank = get_bank().pay(claim_id=claim_id, payee_type=payment["payee_type"], payee_name=payment["payee_name"],
                          account_no=payment["account_no"], ifsc=payment["ifsc"], amount=payment["amount"])
    payment.update(txn_ref=bank["txn_ref"], issued_by=actor.name, issued_at=now_iso())
    _move(claim, payment, "issued", actor, {"txn_ref": bank["txn_ref"]})
    bank_actor = Actor(workflow.get_workflow().system_actor, "mock bank")
    _move(claim, payment, bank["status"], bank_actor, {"bank_status": bank["status"], "reason": bank.get("reason")})
    store.save_claim(claim)
    return payment


def reconcile(actor: Actor, claim_id: str, payment_id: str) -> dict:
    require_role(actor, *_flow()["reconcile_roles"])
    claim, payment = _load(actor, claim_id, payment_id, "settled")
    if payment["reconciled"]:
        raise Conflict("Already reconciled")
    record = get_bank().get_payment(payment["txn_ref"])
    if record is None or record["status"] != "settled" or record["amount"] != payment["amount"]:
        raise Conflict("The bank record does not confirm this payment")
    payment.update(reconciled=True, reconciled_by=actor.name, reconciled_at=now_iso(),
                   bank_settled_at=record["settled_at"])
    store.save_claim(claim)
    event(claim_id, "payment_reconciled", actor, {"payment_id": payment_id, "txn_ref": payment["txn_ref"]})
    if all(p["status"] == "settled" and p["reconciled"] for p in claim["payments"]
           if p["status"] not in ("failed", "returned")):
        wf = workflow.get_workflow()
        return workflow.transition(claim_id, "settled", wf.system_actor, "payment reconciliation",
                                   {"reason": "Every payment settled and reconciled"})
    return store.get_claim(claim_id)


def finance_queue() -> list[dict]:
    """Payments waiting for finance, across claims."""
    rows = []
    for claim in store.list_claims(["payment_in_progress", "settled", "closed"]):
        for p in claim.get("payments", []):
            rows.append({"claim_id": claim["id"], "claim_no": claim["claim_no"], "claim_status": claim["status"], **p})
    return rows
