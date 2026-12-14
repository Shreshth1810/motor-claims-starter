"""Claims operations shortcuts: fewer clicks, the same decisions.

Two things, both built from the existing services so every rule, role check and status move still happens
the same way and every acceptance is recorded in the person's name:

1. Combined actions: "accept the AI and decide" in one click (accept all documents and register, accept the risk
   explanation and route, accept the parts list and approve the repair scope, match the invoice and send to
   adjudication, accept the summary and approve). Override stays available on every AI result.
2. Automatic AI runs: when a combined action takes the claim into a stage that starts with an AI or system step
   (triage, damage analysis, admissibility summary, preparing the payment), that step runs straight away. AI never
   changes a claim's status: these runs only produce a result for a person to read and decide on. If an
   automatic run fails (e.g. the AI provider is down), the claim stays where it is and the manual button for that
   step is offered again; the failure is recorded on the timeline.
"""
from __future__ import annotations

from pydantic import ValidationError

from src.ai.provider import ProviderError
from src.core import rules, store
from src.services import adjudication, assessment, decisions, evidence, payment, registration, review, triage
from src.services.common import Actor, Conflict, ServiceError, claim_for, event, require_role


# --- helpers -------------------------------------------------------------------------------------

def _auto(claim_id: str, actor: Actor, step: str, fn, *args) -> bool:
    """Run an automatic step; on failure record it and leave the manual button to the person."""
    try:
        fn(actor, claim_id, *args)
        return True
    except (ProviderError, ServiceError, ValidationError) as exc:
        event(claim_id, "auto_step_skipped", actor, {"step": step, "reason": f"{type(exc).__name__}: {exc}"[:300]})
        return False


def _accept(actor: Actor, result_id: str | None, what: str) -> None:
    """Accept an AI result in this person's name unless someone already decided it (accepted or overridden)."""
    if not result_id:
        raise Conflict(f"There is no {what} to accept yet")
    result = store.get_ai_result(result_id)
    if result and result["decision"] is None:
        decisions.decide(actor, result_id, "accepted", note="Accepted with the combined action")


# --- documents and registration -----------------------------------------------------------------

def _counting(claim: dict) -> list[dict]:
    """The documents that count, as the checklist sees them: for one-file types (RC, DL) only the newest upload;
    a replaced file is neither offered for Accept all nor allowed to block registration."""
    single = {spec["id"] for spec in rules.mandatory_documents(claim["claim_type"]) if not spec.get("multiple")}
    newest = {}
    for d in claim.get("documents", []):
        if d["doc_type"] in single:
            newest[d["doc_type"]] = d["id"]
    return [d for d in claim.get("documents", []) if d["doc_type"] not in single or newest[d["doc_type"]] == d["id"]]


def passing_documents(claim: dict) -> list[dict]:
    """Documents that count, whose AI check and rule checks passed and that nobody has decided yet."""
    return [d for d in _counting(claim)
            if d.get("ai_result_id") and d.get("decision") is None and d.get("verdict") == "pass"]


def undecided_failing(claim: dict) -> list[dict]:
    return [d for d in _counting(claim)
            if d.get("ai_result_id") and d.get("decision") is None and d.get("verdict") != "pass"]


def accept_all_documents(actor: Actor, claim_id: str) -> dict:
    """Accept every passing document check in one go. Failing ones are left for the person to look at one by
    one (accept or override)."""
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    docs = passing_documents(claim)
    if not docs:
        raise Conflict("No passing document checks are waiting for a decision")
    for d in docs:
        decisions.decide(actor, d["ai_result_id"], "accepted", note="Accepted with Accept all")
    return {"accepted": [d["id"] for d in docs], "left_for_review": [d["id"] for d in undecided_failing(claim)]}


def accept_all_and_register(actor: Actor, claim_id: str) -> dict:
    """Accept every passing document check, then register the claim (claim number, SLA clock)."""
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    failing = undecided_failing(claim)
    if failing:
        raise Conflict("Look at the failing document(s) first: " + ", ".join(d["label"] for d in failing))
    if passing_documents(claim):
        accept_all_documents(actor, claim_id)
    return registration.register(actor, claim_id, by="vehicle_no")


# --- triage ----------------------------------------------------------------------------------------

def send_to_triage(actor: Actor, claim_id: str) -> dict:
    """Evidence complete; triage (rules score and route, AI explanation) then runs automatically."""
    evidence.complete(actor, claim_id)
    _auto(claim_id, actor, "triage", triage.run)
    return store.get_claim(claim_id)


def accept_and_route(actor: Actor, claim_id: str) -> dict:
    """Accept the AI risk explanation (unless already decided) and confirm the claim type and the rules' routes.
    The digital damage analysis then runs automatically."""
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    tri = claim.get("triage")
    if not tri:
        raise Conflict("Run triage first")
    if tri.get("risk", {}).get("hard_stops"):
        raise Conflict("A hard stop applies; rejection is handled from Case 4")
    _accept(actor, tri.get("ai_result_id"), "risk explanation")
    claim = triage.confirm(actor, claim_id, claim["claim_type"], tri["route"]["routes"])
    if claim["status"] == "in_review" and "digital" in tri["route"]["routes"]:
        _auto(claim_id, actor, "damage analysis", review.analyse)
    return store.get_claim(claim_id)


# --- digital review and Gate 1 ---------------------------------------------------------------------

def findings_match_estimate(claim: dict) -> bool:
    """True when the AI's parts list maps onto the catalogue and agrees line by line with the garage estimate,
    so the parts list can be accepted and the scope approved in one step."""
    route = next((r for r in (claim.get("review") or {}).get("routes", []) if r["route"] == "digital"), None)
    est = evidence.current_estimate(claim)
    if not route or not route.get("suggested_findings") or not est:
        return False
    if not all(f.get("part_id") for f in route["suggested_findings"]):
        return False
    rows = rules.compare_estimate([{"part_id": f["part_id"], "part": f.get("part"), "action": f["action"]}
                                   for f in route["suggested_findings"]], est["lines"])
    return all(r["ok"] for r in rows)


def accept_findings_and_approve(actor: Actor, claim_id: str) -> dict:
    """Accept the AI parts list unchanged and, as it matches the estimate, approve the repair scope (Gate 1)."""
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    if not findings_match_estimate(claim):
        raise Conflict("The parts list and the estimate differ: check them in the Survey and Assessment tabs")
    route = next(r for r in claim["review"]["routes"] if r["route"] == "digital")
    review.submit_findings(actor, claim_id, [{k: f[k] for k in ("part_id", "action", "severity")}
                                             for f in route["suggested_findings"]])
    return assessment.approve_scope(actor, claim_id)


# --- invoice, adjudication and Gate 2 ----------------------------------------------------------------

def match_and_send(actor: Actor, claim_id: str) -> dict:
    """Match the garage's invoice to the approved scope and send the claim to adjudication; the AI admissibility
    summary is then prepared automatically."""
    assessment.match_invoice(actor, claim_id)
    adjudication.send(actor, claim_id)
    _auto(claim_id, actor, "admissibility summary", adjudication.summary)
    return store.get_claim(claim_id)


def accept_and_approve(actor: Actor, claim_id: str) -> dict:
    """Accept the AI admissibility summary (unless already decided) and approve the amount within this person's
    authority (Gate 2). The payment to the garage is then prepared automatically for finance."""
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    amount = (claim.get("assessment") or {}).get("assessed_net")
    level = actor.user.get("authority_level")
    if amount is not None and (not level or not rules.can_approve(level, amount)):
        raise Conflict(f"Rs {amount:,.2f} is above your approval authority; escalation is Case 9")
    _accept(actor, (claim.get("adjudication") or {}).get("ai_result_id"), "admissibility summary")
    adjudication.decide(actor, claim_id, "approve")
    _auto(claim_id, actor, "prepare payment", payment.prepare)
    return store.get_claim(claim_id)
