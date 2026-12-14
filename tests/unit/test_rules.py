"""Rules engine against the plan's values (docs/BUILD_PLAN.md "Rules and sample values")."""
from datetime import date

import pytest

from src.core import rules


@pytest.mark.parametrize("months,pct", [
    (0, 0), (6, 0), (7, 5), (12, 5), (13, 10), (24, 10), (30, 15), (36, 15), (40, 25), (48, 25),
    (55, 35), (60, 35), (61, 40), (120, 40), (121, 50), (200, 50),
])
def test_metal_depreciation_by_age(months, pct):
    assert rules.parts_depreciation_pct("metal", months) == pct


@pytest.mark.parametrize("material,pct", [
    ("plastic", 50), ("rubber", 50), ("nylon", 50), ("tyre", 50), ("tube", 50), ("battery", 50),
    ("airbag", 50), ("fibreglass", 30), ("glass", 0), ("paint_material", 50), ("labour", 0),
])
def test_flat_depreciation_by_material(material, pct):
    assert rules.parts_depreciation_pct(material, 40) == pct


def test_zero_dep_waives_depreciation():
    assert rules.parts_depreciation_pct("plastic", 40, zero_dep=True) == 0
    assert rules.parts_depreciation_pct("metal", 100, zero_dep=True) == 0


def test_unknown_material():
    with pytest.raises(rules.RulesError):
        rules.parts_depreciation_pct("unobtainium", 10)


@pytest.mark.parametrize("months,pct", [(3, 5), (6, 5), (9, 15), (12, 15), (18, 20), (30, 30), (45, 40), (60, 50), (61, None)])
def test_idv_depreciation(months, pct):
    assert rules.idv_depreciation_pct(months) == pct


@pytest.mark.parametrize("cc,amount", [(998, 1000), (1197, 1000), (1500, 1000), (1501, 2000), (2184, 2000)])
def test_standard_deductible(cc, amount):
    assert rules.standard_deductible(cc) == amount


def test_total_loss_over_75_percent_of_idv():
    assert rules.is_total_loss(750_001, 1_000_000)
    assert not rules.is_total_loss(750_000, 1_000_000)
    assert not rules.is_total_loss(100_000, 1_000_000)


@pytest.mark.parametrize("signals,score,band", [
    ([], 0, "low"),
    (["late_intimation_1_7d", "night_single_vehicle"], 20, "low"),
    (["early_loss", "late_intimation_1_7d"], 35, "medium"),
    (["duplicate_photo", "high_estimate_ratio"], 55, "medium"),
    (["duplicate_photo", "early_loss"], 65, "high"),
    (["duplicate_photo", "photo_mismatch", "early_loss", "late_intimation_7d"], 100, "high"),  # 120 capped
])
def test_risk_score_and_band(signals, score, band):
    result = rules.risk_score(signals)
    assert (result["score"], result["band"]) == (score, band)


def test_band_edges():
    assert rules.risk_band(30) == "low"
    assert rules.risk_band(31) == "medium"
    assert rules.risk_band(60) == "medium"
    assert rules.risk_band(61) == "high"


def test_hard_stop_rejects_whatever_the_score():
    result = rules.risk_score([], hard_stops=["invalid_dl"])
    assert result["band"] == "low"
    assert result["recommendation"] == "reject"
    assert result["hard_stops"][0]["id"] == "invalid_dl"


def test_high_risk_recommends_siu():
    assert rules.risk_score(["duplicate_photo", "early_loss"])["recommendation"] == "siu"


def test_unknown_signal():
    with pytest.raises(rules.RulesError):
        rules.risk_score(["bad_vibes"])


@pytest.mark.parametrize("kwargs,routes,total_loss", [
    (dict(claim_type="od", estimate=30_000, idv=500_000, risk_band="low"), ["digital"], False),
    (dict(claim_type="od", estimate=50_000, idv=500_000, risk_band="low"), ["digital"], False),
    (dict(claim_type="od", estimate=50_001, idv=500_000, risk_band="low"), ["survey"], False),
    (dict(claim_type="od", estimate=30_000, idv=500_000, risk_band="medium"), ["survey"], False),
    (dict(claim_type="od", estimate=30_000, idv=500_000, risk_band="high"), ["survey", "siu"], False),
    (dict(claim_type="od", estimate=400_000, idv=500_000, risk_band="low"), ["survey"], True),
    (dict(claim_type="od", estimate=80_000, idv=500_000, risk_band="high"), ["survey", "siu"], False),
    (dict(claim_type="theft", idv=500_000), ["siu"], False),
    (dict(claim_type="tp"), ["legal"], False),
    (dict(claim_type="pa"), ["specialist"], False),
    (dict(claim_type="pa", risk_band="high"), ["specialist", "siu"], False),
    (dict(claim_type="od", estimate=30_000, idv=500_000, tp_involved=True), ["digital", "legal"], False),
])
def test_routing(kwargs, routes, total_loss):
    result = rules.route_claim(**kwargs)
    assert result["routes"] == routes
    assert result["total_loss_path"] is total_loss


@pytest.mark.parametrize("amount,level", [
    (10_000, "handler"), (50_000, "handler"), (50_001, "senior_handler"), (200_000, "senior_handler"),
    (200_001, "claims_manager"), (1_000_000, "claims_manager"), (1_000_001, "claims_committee"),
])
def test_authority_level(amount, level):
    assert rules.authority_level(amount) == level


def test_can_approve():
    assert rules.can_approve("handler", 50_000)
    assert not rules.can_approve("handler", 50_001)
    assert rules.can_approve("claims_manager", 150_000)


def test_finance_second_approver():
    assert not rules.finance_needs_second_approver(500_000)
    assert rules.finance_needs_second_approver(500_001)


def test_ncb():
    assert rules.next_ncb(20, had_od_claim=True) == 0
    assert rules.next_ncb(20, had_od_claim=False) == 25
    assert rules.next_ncb(50, had_od_claim=False) == 50
    with pytest.raises(rules.RulesError):
        rules.next_ncb(30, False)


def test_mandatory_documents():
    od = [d["id"] for d in rules.mandatory_documents("od")]
    assert od == ["claim_form", "policy", "rc", "dl", "id_address", "damage_photos", "estimate"]
    od_reimb = [d["id"] for d in rules.mandatory_documents("od", {"reimbursement"})]
    assert "repair_bills" in od_reimb
    theft = [d["id"] for d in rules.mandatory_documents("theft")]
    assert {"fir", "ntc", "rto_ack", "keys", "discharge_voucher"} <= set(theft)
    with pytest.raises(rules.RulesError):
        rules.mandatory_documents("spaceship")


def test_vehicle_age_months():
    assert rules.vehicle_age_months(date(2024, 6, 15), date(2026, 6, 14)) == 23
    assert rules.vehicle_age_months(date(2024, 6, 15), date(2026, 6, 15)) == 24
