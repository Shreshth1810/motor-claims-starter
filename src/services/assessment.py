"""Loss assessment (repair path): the garage's itemised estimate, line-by-line comparison with the accepted damage
findings, Gate 1 (repair scope with insurer and customer shares), repair, the final invoice and matching it to
the scope. Every amount comes from the rules engine."""
from __future__ import annotations

from src.core import rules, store
from src.core.config import rules_config
from src.services.common import (
    Actor, Conflict, ServiceError, claim_for, event, move, now_iso, parts_by_id, require_role, require_status,
    vehicle_age_months,
)
from src.services.evidence import current_estimate

ESTIMATE_STATUSES = ("evidence_pending", "under_triage", "in_review", "in_assessment")


def price_lines(claim: dict, raw_lines: list[dict]) -> list[dict]:
    """Price estimate lines: parts and paint material from the parts catalogue for the car's body type, labour
    at the garage's hourly rate. Raw lines: {kind: part|paint_material, part_id, qty} or {kind: labour,
    description, hours}."""
    if not raw_lines:
        raise ServiceError("The estimate has no lines")
    catalogue = parts_by_id()
    segment = claim["vehicle"]["body_type"]
    rate = claim["garage"]["labour_rate_per_hour"]
    priced = []
    for i, raw in enumerate(raw_lines, start=1):
        kind = raw.get("kind")
        if kind in ("part", "paint_material"):
            part = catalogue.get(raw.get("part_id"))
            if part is None:
                raise ServiceError(f"Line {i}: unknown catalogue part {raw.get('part_id')}")
            if (kind == "paint_material") != (part["material"] == "paint_material"):
                raise ServiceError(f"Line {i}: {part['name']} is not a {kind.replace('_', ' ')} item")
            qty = float(raw.get("qty") or 1)
            unit = part["price_by_segment"][segment]
            priced.append({"line_id": f"L{i}", "kind": kind, "part_id": part["id"], "description": part["name"],
                           "material": part["material"], "qty": qty, "rate": unit,
                           "amount": float(rules.money(unit * qty))})
        elif kind == "labour":
            hours = float(raw.get("hours") or 0)
            if hours <= 0 or not (raw.get("description") or "").strip():
                raise ServiceError(f"Line {i}: labour needs a description and hours")
            priced.append({"line_id": f"L{i}", "kind": "labour", "part_id": None,
                           "description": raw["description"].strip(), "material": "labour", "qty": hours,
                           "rate": rate, "amount": float(rules.money(rate * hours))})
        else:
            raise ServiceError(f"Line {i}: kind must be part, paint_material or labour")
    return priced


def _own_garage(actor: Actor, claim: dict) -> None:
    require_role(actor, "garage")
    if claim["garage"]["id"] != actor.linked.get("garage_id"):
        raise Conflict("This claim is assigned to another garage")


def submit_estimate(actor: Actor, claim_id: str, lines: list[dict]) -> dict:
    claim = claim_for(actor, claim_id)
    _own_garage(actor, claim)
    require_status(claim, *ESTIMATE_STATUSES)
    if claim.get("scope"):
        raise Conflict("The repair scope is already approved; changes go through a supplement (Case 6)")
    priced = price_lines(claim, lines)
    for est in claim.get("estimates", []):
        if est["status"] == "submitted":
            est["status"] = "superseded"
    version = len(claim.get("estimates", [])) + 1
    estimate = {"id": f"EST-{version}", "version": version, "type": "initial", "garage_id": claim["garage"]["id"],
                "lines": priced, "totals": rules.estimate_totals(priced), "status": "submitted",
                "submitted_by": actor.name, "submitted_at": now_iso()}
    claim.setdefault("estimates", []).append(estimate)
    store.save_claim(claim)
    event(claim_id, "estimate_submitted", actor, {"estimate_id": estimate["id"], "total": estimate["totals"]["total"]})
    return estimate


def _calc(claim: dict, lines: list[dict]) -> dict:
    policy = claim["policy"]
    return rules.assess_lines(lines, vehicle_age_months=vehicle_age_months(claim),
                              engine_cc=claim["vehicle"]["engine_cc"], zero_dep="zero_dep" in policy["addons"],
                              voluntary_deductible=policy.get("voluntary_deductible") or 0)


def comparison(claim: dict) -> list[dict]:
    est = current_estimate(claim)
    findings = (claim.get("review") or {}).get("findings") or []
    return rules.compare_estimate(findings, est["lines"]) if est else []


def scope_preview(claim: dict) -> dict | None:
    """Gate 1 figures for the current estimate: insurer share and customer share."""
    est = current_estimate(claim)
    return _calc(claim, est["lines"]) if est else None


def approve_scope(actor: Actor, claim_id: str, note: str | None = None) -> dict:
    """Gate 1: ops authorises the repair scope; the insurer and customer shares are fixed."""
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    require_status(claim, "in_assessment")
    est = current_estimate(claim)
    if est is None:
        raise Conflict("No garage estimate to approve")
    if not (claim.get("review") or {}).get("findings"):
        raise Conflict("No accepted damage findings to compare with")
    rows = comparison(claim)
    issues = [r for r in rows if not r["ok"]]
    if issues and not (note or "").strip():
        raise Conflict(f"{len(issues)} estimate line(s) differ from the findings; add a note to approve anyway")
    calc = _calc(claim, est["lines"])
    claim["scope"] = {"estimate_id": est["id"], "lines": est["lines"], "calc": calc,
                      "insurer_share": calc["insurer_share"], "customer_share": calc["customer_share"],
                      "comparison": rows, "note": note, "approved_by": actor.name, "approved_at": now_iso()}
    store.save_claim(claim)
    return move(claim_id, "scope_approved", actor, {"gate": 1, "estimate_id": est["id"],
                                                    "insurer_share": calc["insurer_share"],
                                                    "customer_share": calc["customer_share"]})


def start_repair(actor: Actor, claim_id: str) -> dict:
    claim = claim_for(actor, claim_id)
    _own_garage(actor, claim)
    require_status(claim, "scope_approved")
    claim["repair"] = {"started_at": now_iso(), "started_by": actor.name}
    store.save_claim(claim)
    return move(claim_id, "repair_in_progress", actor, {"repair": "started"})


def submit_invoice(actor: Actor, claim_id: str, lines: list[dict] | None = None, invoice_no: str | None = None) -> dict:
    """The garage's final invoice. Lines default to the approved scope; the garage may lower an amount."""
    claim = claim_for(actor, claim_id)
    _own_garage(actor, claim)
    require_status(claim, "repair_in_progress")
    scope = {l["line_id"]: l for l in claim["scope"]["lines"]}
    if lines is None:
        invoice_lines = [dict(l) for l in claim["scope"]["lines"]]
    else:
        invoice_lines = []
        for raw in lines:
            base = scope.get(raw.get("line_id"))
            if base is None:
                raise ServiceError(f"Invoice line {raw.get('line_id')} is not in the approved scope")
            invoice_lines.append({**base, "amount": float(rules.money(raw.get("amount", base["amount"])))})
    claim.setdefault("repair", {})["invoice"] = {
        "invoice_no": invoice_no or f"INV-{claim['garage']['id']}-{claim['claim_no'][-6:]}",
        "lines": invoice_lines, "totals": rules.estimate_totals(invoice_lines),
        "submitted_by": actor.name, "submitted_at": now_iso()}
    store.save_claim(claim)
    event(claim_id, "invoice_submitted", actor, {"total": claim["repair"]["invoice"]["totals"]["total"]})
    return claim["repair"]["invoice"]


def match_invoice(actor: Actor, claim_id: str) -> dict:
    """Ops matches the invoice to the approved scope; the rules engine computes the assessed loss."""
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    require_status(claim, "repair_in_progress")
    invoice = (claim.get("repair") or {}).get("invoice")
    if invoice is None:
        raise Conflict("The garage has not submitted its invoice yet")
    have = {d["doc_type"] for d in claim.get("documents", [])}
    needed = [d for d in rules_config()["uploads"]["invoice_documents_required"] if d not in have]
    if needed:
        raise Conflict(f"Waiting for the garage's {', '.join(needed).replace('_', ' ')}")
    issues = rules.match_invoice(claim["scope"]["lines"], invoice["lines"])
    if issues:
        raise Conflict("Invoice does not match the approved scope: " + "; ".join(issues))
    calc = _calc(claim, invoice["lines"])
    claim["assessment"] = {"loss_class": "repair", "basis": "invoice matched to approved scope",
                           "invoice_no": invoice["invoice_no"], "calc": calc,
                           "insurer_share": calc["insurer_share"], "customer_share": calc["customer_share"],
                           "assessed_net": calc["insurer_share"], "assessed_by": actor.name, "assessed_at": now_iso()}
    store.save_claim(claim)
    return move(claim_id, "assessed", actor, {"assessed_net": calc["insurer_share"], "invoice": invoice["invoice_no"]})
