"""Rules engine. Pure functions over config/rules.yaml: no AI, no database.

Each function takes an optional `rules` dict (defaults to the loaded rules.yaml) so tests and what-if views
can pass their own values.
"""
from __future__ import annotations

from datetime import date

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
