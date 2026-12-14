"""Triage: cover check, fraud signals and risk score (rules engine), the AI explanation, and the route."""
from __future__ import annotations

from datetime import date, datetime

from src.adapters import get_iib
from src.ai import tasks
from src.core import rules, store
from src.services.common import (
    Actor, Conflict, ServiceError, claim_for, event, loss_date, move, now_iso, require_decided, require_role,
    require_status,
)
from src.services.evidence import current_estimate

SUPPORTED_ROUTES = {"digital"}          # on-site survey is Case 5, SIU Case 11, legal Case 14, specialist Case 15


def assess(claim: dict) -> dict:
    """Everything triage shows, computed by the rules engine from claim facts and IIB history."""
    policy = claim["policy"]
    in_force = rules.policy_in_force(loss_date(claim), date.fromisoformat(policy["start_date"]),
                                     date.fromisoformat(policy["end_date"]))
    dl_docs = [d for d in claim.get("documents", []) if d["doc_type"] == "dl"]
    dl_ok = all(c["passed"] for d in dl_docs for c in d.get("rule_checks", [])) if dl_docs else None
    hard_stops = []
    if not in_force:
        hard_stops.append("policy_not_in_force")
    if dl_ok is False:
        hard_stops.append("invalid_dl")
    iib = get_iib().history(claim["vehicle"]["reg_no"])
    estimate = current_estimate(claim)
    estimate_total = estimate["totals"]["total"] if estimate else None
    signals = rules.fraud_signals(
        claim_type=claim["claim_type"], loss_at=datetime.fromisoformat(claim["loss"]["at"]),
        intimated_at=datetime.fromisoformat(claim["intimated_at"]),
        policy_start=date.fromisoformat(policy["start_date"]),
        iib_claim_dates=[date.fromisoformat(h["claim_date"]) for h in iib], estimate=estimate_total,
        idv=policy["idv"], single_vehicle=not claim.get("third_party_involved"),
    )
    risk = rules.risk_score(signals, hard_stops)
    route = rules.route_claim(claim["claim_type"], estimate_total, policy["idv"], risk["band"],
                              claim.get("third_party_involved", False))
    return {
        "cover": {"in_force": in_force, "policy_start": policy["start_date"], "policy_end": policy["end_date"],
                  "loss_date": claim["loss"]["date"], "section": "Section I - own damage",
                  "dl_valid_on_loss_date": dl_ok},
        "iib_claims": iib,
        "estimate_total": estimate_total,
        "risk": risk,
        "route": route,
    }


def run(actor: Actor, claim_id: str) -> dict:
    """Compute the triage panel and ask the AI to explain the rules engine's score."""
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    require_status(claim, "under_triage")
    result = assess(claim)
    risk = result["risk"]
    ai = tasks.score_risk({
        "score": risk["score"], "band": risk["band"],
        "contributions": [{"id": c["id"], "label": c["label"], "weight": c["weight"]} for c in risk["contributions"]],
        "hard_stops": [h["id"] for h in risk["hard_stops"]],
        "claim_summary": f"{claim['claim_type'].upper()} claim: {claim['loss']['description']}. "
                         f"Estimate {result['estimate_total']}; IDV {claim['policy']['idv']}.",
    }, claim_id=claim_id)
    claim = store.get_claim(claim_id)
    claim["triage"] = {**result, "ai_result_id": ai["id"], "run_by": actor.name, "run_at": now_iso()}
    store.save_claim(claim)
    event(claim_id, "triage_run", actor, {"score": risk["score"], "band": risk["band"],
                                          "routes": result["route"]["routes"]})
    return claim["triage"]


def confirm(actor: Actor, claim_id: str, claim_type: str, routes: list[str], note: str | None = None) -> dict:
    """Ops confirms the claim type and route; the claim moves to In review."""
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    require_status(claim, "under_triage")
    triage = claim.get("triage")
    if not triage:
        raise Conflict("Run triage first")
    require_decided(triage.get("ai_result_id"), "risk explanation")
    if triage["risk"]["hard_stops"]:
        raise Conflict("A hard stop applies; rejection is handled from Case 4")
    if claim_type != claim["claim_type"]:
        raise Conflict("Changing the claim type is not supported yet")
    suggested = triage["route"]["routes"]
    missing = [r for r in suggested if r not in routes]
    if missing:
        raise Conflict(f"The rules require these routes: {', '.join(missing)}")
    unsupported = [r for r in routes if r not in SUPPORTED_ROUTES]
    if unsupported:
        raise Conflict(f"Route not built yet: {', '.join(unsupported)} (see the roadmap cases)")
    if not routes:
        raise ServiceError("Choose at least one route")
    labels = rules.rules_config()["routing"]["routes"]
    claim["risk_score"] = triage["risk"]["score"]
    claim["risk_band"] = triage["risk"]["band"]
    claim["triage"].update(confirmed_by=actor.name, confirmed_at=now_iso(), confirmed_routes=routes, note=note)
    claim["review"] = {"routes": [{"route": r, "label": labels[r], "status": "open",
                                   "inspection_type": "video" if r == "digital" else "on_site"} for r in routes]}
    store.save_claim(claim)
    return move(claim_id, "in_review", actor, {"routes": routes, "risk_band": claim["risk_band"]})
