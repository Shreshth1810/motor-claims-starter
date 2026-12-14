"""Rules engine. Pure functions over config/rules.yaml: no AI, no database.

Each function takes an optional `rules` dict (defaults to the loaded rules.yaml) so tests and what-if views
can pass their own values.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from src.core.config import rules_config
from src.core.timeutil import months_between


class RulesError(ValueError):
    pass


def _r(rules: dict | None) -> dict:
    return rules if rules is not None else rules_config()


def _bracket(table: list[dict], value: float, key: str) -> dict:
    """First row whose upper bound (inclusive) covers value; a null bound means 'and above'."""
    for row in table:
        bound = row[key]
        if bound is None or value <= bound:
            return row
    raise RulesError(f"No bracket covers {value}")


def vehicle_age_months(registration_date: date, on_date: date) -> int:
    return months_between(registration_date, on_date)


# --- depreciation --------------------------------------------------------------------------------

def parts_depreciation_pct(material: str, vehicle_age_months: int, zero_dep: bool = False,
                           rules: dict | None = None) -> int:
    """Depreciation percent on a part by material and vehicle age. Zero-dep cover waives it."""
    if zero_dep:
        return 0
    cfg = _r(rules)["parts_depreciation"]
    material = material.lower()
    if material == "metal":
        return _bracket(cfg["metal_by_age"], vehicle_age_months, "max_months")["pct"]
    if material in cfg["by_material"]:
        return cfg["by_material"][material]
    raise RulesError(f"Unknown part material: {material!r}")


def idv_depreciation_pct(vehicle_age_months: int, rules: dict | None = None) -> int | None:
    """IDV depreciation percent by age. None beyond 5 years: IDV is agreed between insurer and customer."""
    table = _r(rules)["idv_depreciation"]
    if vehicle_age_months > table[-1]["max_months"]:
        return None
    return _bracket(table, vehicle_age_months, "max_months")["pct"]


# --- deductibles, total loss, NCB ----------------------------------------------------------------

def standard_deductible(engine_cc: int, rules: dict | None = None) -> int:
    return _bracket(_r(rules)["deductibles"]["standard"], engine_cc, "max_cc")["amount"]


def is_total_loss(repair_cost: float, idv: float, rules: dict | None = None) -> bool:
    """Total loss when repair cost is over the threshold share of IDV (75%)."""
    if idv <= 0:
        raise RulesError("IDV must be positive")
    return repair_cost > _r(rules)["total_loss"]["repair_cost_idv_ratio"] * idv


def next_ncb(current_pct: int, had_od_claim: bool, rules: dict | None = None) -> int:
    """NCB at renewal: reset to 0 after an OD claim, otherwise the next slab up (capped at the top slab)."""
    cfg = _r(rules)["ncb"]
    slabs = cfg["slabs"]
    if current_pct not in slabs:
        raise RulesError(f"{current_pct}% is not an NCB slab")
    if had_od_claim and cfg["reset_on_od_claim"]:
        return 0
    idx = slabs.index(current_pct)
    return slabs[min(idx + 1, len(slabs) - 1)]


# --- risk ----------------------------------------------------------------------------------------

def risk_band(score: int, rules: dict | None = None) -> str:
    for band in _r(rules)["risk_bands"]["bands"]:
        if band["min"] <= score <= band["max"]:
            return band["band"]
    raise RulesError(f"No risk band for score {score}")


def risk_score(signals: list[str], hard_stops: list[str] | None = None, rules: dict | None = None) -> dict:
    """Score and band from fraud-signal ids. Hard stops force a 'reject' recommendation whatever the score."""
    cfg = _r(rules)
    weights = {s["id"]: s for s in cfg["fraud_signals"]}
    stops = {h["id"]: h for h in cfg["hard_stops"]}
    contributions = []
    for sid in dict.fromkeys(signals):           # de-duplicate, keep order
        if sid not in weights:
            raise RulesError(f"Unknown fraud signal: {sid!r}")
        contributions.append({"id": sid, "label": weights[sid]["label"], "weight": weights[sid]["weight"]})
    raw = sum(c["weight"] for c in contributions)
    score = min(raw, cfg["risk_bands"]["max_score"])
    band = risk_band(score, rules)
    hits = []
    for hid in dict.fromkeys(hard_stops or []):
        if hid not in stops:
            raise RulesError(f"Unknown hard stop: {hid!r}")
        hits.append(dict(stops[hid]))
    if hits:
        recommendation = "reject"
    elif band == "high":
        recommendation = "siu"
    else:
        recommendation = "continue"
    return {"score": score, "raw_score": raw, "band": band, "contributions": contributions,
            "hard_stops": hits, "recommendation": recommendation}


# --- routing -------------------------------------------------------------------------------------

def route_claim(claim_type: str, estimate: float | None = None, idv: float | None = None,
                risk_band: str = "low", tp_involved: bool = False, rules: dict | None = None) -> dict:
    """Review routes for a claim. Routes run in parallel; the claim leaves review when all finish."""
    cfg = _r(rules)["routing"]
    routes: list[str] = []
    reasons: list[str] = []
    total_loss_path = False

    if claim_type == "theft":
        routes.append("siu")
        reasons.append("Theft goes to SIU and waits for the NTC and RTO letter")
    elif claim_type == "tp":
        routes.append("legal")
        reasons.append("Third-party injury or property goes to legal review")
    elif claim_type == "pa":
        routes.append("specialist")
        reasons.append("PA claim goes to specialist review of medical documents")
    elif claim_type in ("od", "total_loss"):
        if claim_type == "total_loss" or (estimate is not None and idv and estimate > cfg["total_loss_route_ratio"] * idv):
            routes.append("survey")
            total_loss_path = True
            reasons.append("Estimate over 75% of IDV: on-site survey, then the total-loss path")
        elif estimate is None:
            routes.append("survey")
            reasons.append("No estimate yet: on-site survey")
        elif estimate > cfg["digital_review_max_estimate"] or risk_band == "medium":
            routes.append("survey")
            reasons.append("OD over Rs 50,000 or medium risk: on-site survey")
        elif risk_band == "high":
            routes.append(cfg["high_risk_small_od_route"])
            reasons.append("Small OD claim with high risk: on-site survey")
        else:
            routes.append("digital")
            reasons.append("OD up to Rs 50,000 and low risk: digital review")
        if tp_involved:
            routes.append("legal")
            reasons.append("Third party involved: legal review")
    else:
        raise RulesError(f"Unknown claim type: {claim_type!r}")

    if risk_band == "high" and "siu" not in routes:
        routes.append("siu")
        reasons.append("High risk: SIU in parallel with the other routes")
    return {"routes": routes, "total_loss_path": total_loss_path, "reasons": reasons}


# --- authority -----------------------------------------------------------------------------------

def authority_level(amount: float, rules: dict | None = None) -> str:
    """Lowest authority level that can approve this amount."""
    return _bracket(_r(rules)["authority_limits"], amount, "max_amount")["level"]


def can_approve(level: str, amount: float, rules: dict | None = None) -> bool:
    levels = [row["level"] for row in _r(rules)["authority_limits"]]
    if level not in levels:
        raise RulesError(f"Unknown authority level: {level!r}")
    return levels.index(level) >= levels.index(authority_level(amount, rules))


def finance_needs_second_approver(amount: float, rules: dict | None = None) -> bool:
    return amount > _r(rules)["finance"]["checker_max_per_payment"]


# --- documents -----------------------------------------------------------------------------------

def mandatory_documents(claim_type: str, conditions: set[str] | None = None, rules: dict | None = None) -> list[dict]:
    """Documents for a claim type: the all-types list plus the type's list. Items with a `when` are included
    only if that condition (e.g. 'reimbursement', 'hypothecated', 'fatal') is given."""
    cfg = _r(rules)["mandatory_documents"]
    if claim_type not in cfg or claim_type == "all_types":
        raise RulesError(f"Unknown claim type: {claim_type!r}")
    conditions = conditions or set()
    docs = [*cfg["all_types"], *cfg[claim_type]]
    return [d for d in docs if "when" not in d or d["when"] in conditions]


# --- cover, intimation, DL -----------------------------------------------------------------------

def policy_in_force(loss_date: date, start_date: date, end_date: date) -> bool:
    return start_date <= loss_date <= end_date


def intimation_hours(loss_at: datetime, intimated_at: datetime) -> float:
    return max((intimated_at - loss_at).total_seconds() / 3600, 0.0)


def late_intimation(loss_at: datetime, intimated_at: datetime, rules: dict | None = None) -> bool:
    """FNOL flag: intimation more than late_intimation_hours (24) after the loss."""
    return intimation_hours(loss_at, intimated_at) > _r(rules)["fraud_thresholds"]["late_intimation_hours"]


def dl_valid_on(loss_date: date, valid_to: date | None, valid_from: date | None = None) -> bool:
    """The DL must be valid on the loss date. A missing expiry date is not valid."""
    if valid_to is None:
        return False
    if valid_from is not None and loss_date < valid_from:
        return False
    return loss_date <= valid_to


def is_night(at: time, rules: dict | None = None) -> bool:
    cfg = _r(rules)["fraud_thresholds"]
    start = time.fromisoformat(cfg["night_start"])
    end = time.fromisoformat(cfg["night_end"])
    return at >= start or at < end if start > end else start <= at < end


def fraud_signals(*, claim_type: str, loss_at: datetime, intimated_at: datetime, policy_start: date,
                  iib_claim_dates: list[date], estimate: float | None, idv: float,
                  single_vehicle: bool, rules: dict | None = None) -> list[str]:
    """Fraud-signal ids that fire for these claim facts. Duplicate-photo, photo-mismatch and theft-key signals
    need data later cases add, so they are not computed here."""
    cfg = _r(rules)["fraud_thresholds"]
    signals = []
    if (loss_at.date() - policy_start).days < cfg["early_loss_days"]:
        signals.append("early_loss")
    hours = intimation_hours(loss_at, intimated_at)
    if hours > cfg["late_intimation_long_days"] * 24:
        signals.append("late_intimation_7d")
    elif hours > cfg["late_intimation_hours"]:
        signals.append("late_intimation_1_7d")
    window_start = loss_at.date() - timedelta(days=round(cfg["iib_repeat_window_months"] * 365 / 12))
    recent = [d for d in iib_claim_dates if window_start <= d <= loss_at.date()]
    if len(recent) >= cfg["iib_repeat_claims_count"]:
        signals.append("iib_repeat_claims")
    if estimate is not None and idv and estimate > cfg["high_estimate_idv_ratio"] * idv:
        signals.append("high_estimate_ratio")
    if claim_type == "od" and single_vehicle and is_night(loss_at.time(), rules):
        signals.append("night_single_vehicle")
    return signals


# --- assessment ----------------------------------------------------------------------------------

def money(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def gst_rate(rules: dict | None = None) -> Decimal:
    return Decimal(str(_r(rules)["assessment"]["gst_rate"]))


def estimate_totals(lines: list[dict], rules: dict | None = None) -> dict:
    """Subtotal, GST and total of priced estimate or invoice lines (before any policy deductions)."""
    subtotal = money(sum(Decimal(str(line["amount"])) for line in lines))
    gst = money(subtotal * gst_rate(rules))
    return {"subtotal": float(subtotal), "gst": float(gst), "total": float(subtotal + gst)}


def assess_lines(lines: list[dict], *, vehicle_age_months: int, engine_cc: int, zero_dep: bool = False,
                 voluntary_deductible: float = 0, rules: dict | None = None) -> dict:
    """Insurer and customer shares for priced lines (kind part, paint_material or labour, with a material).

    Order: depreciation per line, then GST on the depreciated parts plus labour, then deductibles.
    Customer share = depreciation + GST on it + deductibles. Amounts are rupees to 2 decimals.
    """
    rate = gst_rate(rules)
    out_lines = []
    gross = dep_total = Decimal("0")
    for line in lines:
        amount = money(line["amount"])
        material = "labour" if line["kind"] == "labour" else line["material"]
        pct = parts_depreciation_pct(material, vehicle_age_months, zero_dep=zero_dep, rules=rules)
        dep = money(amount * Decimal(pct) / 100)
        gross += amount
        dep_total += dep
        out_lines.append({**line, "depreciation_pct": pct, "depreciation": float(dep),
                          "net": float(amount - dep)})
    gross_gst = money(gross * rate)
    net_before_tax = gross - dep_total
    gst_on_net = money(net_before_tax * rate)
    std = Decimal(standard_deductible(engine_cc, rules))
    vol = money(voluntary_deductible or 0)
    deductibles = std + vol
    insurer = max(net_before_tax + gst_on_net - deductibles, Decimal("0"))
    total = gross + gross_gst
    return {
        "lines": out_lines,
        "gross": float(gross),
        "gst_rate": float(rate),
        "gross_gst": float(gross_gst),
        "gross_total": float(total),
        "depreciation": float(dep_total),
        "gst_on_depreciation": float(gross_gst - gst_on_net),
        "net_before_tax": float(net_before_tax),
        "gst_on_net": float(gst_on_net),
        "standard_deductible": float(std),
        "voluntary_deductible": float(vol),
        "insurer_share": float(money(insurer)),
        "customer_share": float(money(total - insurer)),
        "zero_dep": zero_dep,
        "vehicle_age_months": vehicle_age_months,
    }


def compare_estimate(findings: list[dict], estimate_lines: list[dict]) -> list[dict]:
    """Line-by-line check of the estimate's part lines against the accepted damage findings.

    findings: [{part_id, part, action: repair|replace}]. Returns one row per part with ok True/False and an issue.
    """
    by_part = {f["part_id"]: f for f in findings}
    est_parts = {l["part_id"]: l for l in estimate_lines if l["kind"] == "part"}
    rows = []
    for pid, line in est_parts.items():
        f = by_part.get(pid)
        if f is None:
            rows.append({"part_id": pid, "part": line["description"], "finding": None, "estimate": "replace",
                         "ok": False, "issue": "Replaced in the estimate but not in the damage findings"})
        elif f["action"] == "repair":
            rows.append({"part_id": pid, "part": line["description"], "finding": "repair", "estimate": "replace",
                         "ok": False, "issue": "Findings say repair, estimate replaces the part"})
        else:
            rows.append({"part_id": pid, "part": line["description"], "finding": "replace", "estimate": "replace",
                         "ok": True, "issue": None})
    for pid, f in by_part.items():
        if pid in est_parts:
            continue
        if f["action"] == "replace":
            rows.append({"part_id": pid, "part": f["part"], "finding": "replace", "estimate": None,
                         "ok": False, "issue": "Findings say replace, no part line in the estimate"})
        else:
            rows.append({"part_id": pid, "part": f["part"], "finding": "repair", "estimate": "labour",
                         "ok": True, "issue": None})
    return rows


def match_invoice(scope_lines: list[dict], invoice_lines: list[dict]) -> list[str]:
    """Problems found matching an invoice to the approved scope (empty list = matched).
    Lines match on line_id; an invoice line may not exceed its approved amount or be outside the scope."""
    scope = {l["line_id"]: l for l in scope_lines}
    issues = []
    for line in invoice_lines:
        approved = scope.get(line["line_id"])
        if approved is None:
            issues.append(f"{line['description']}: not in the approved scope")
        elif money(line["amount"]) > money(approved["amount"]):
            issues.append(f"{line['description']}: invoiced {line['amount']} is above the approved {approved['amount']}")
    return issues
