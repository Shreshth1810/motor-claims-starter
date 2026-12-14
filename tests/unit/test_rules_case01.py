"""Rules added for Case 1: cover, intimation, DL validity, fraud signals from facts, assessment, comparison."""
from datetime import date, datetime, time, timedelta

import pytest

from src.core import rules
from src.core.timeutil import IST

# Case 1 estimate lines: Swift (hatchback), Speedline Motors labour Rs 1,100/hour.
CASE1_LINES = [
    {"line_id": "L1", "kind": "part", "part_id": "P-001", "description": "Front bumper", "material": "plastic", "qty": 1, "rate": 6500, "amount": 6500},
    {"line_id": "L2", "kind": "part", "part_id": "P-003", "description": "Front bumper grille", "material": "plastic", "qty": 1, "rate": 2200, "amount": 2200},
    {"line_id": "L3", "kind": "part", "part_id": "P-058", "description": "Bumper clips and fasteners (set)", "material": "nylon", "qty": 1, "rate": 350, "amount": 350},
    {"line_id": "L4", "kind": "paint_material", "part_id": "P-059", "description": "Paint material (per panel)", "material": "paint_material", "qty": 2, "rate": 3500, "amount": 7000},
    {"line_id": "L5", "kind": "labour", "part_id": None, "description": "Bonnet denting", "material": "labour", "qty": 3, "rate": 1100, "amount": 3300},
    {"line_id": "L6", "kind": "labour", "part_id": None, "description": "Bumper remove and refit", "material": "labour", "qty": 2, "rate": 1100, "amount": 2200},
    {"line_id": "L7", "kind": "labour", "part_id": None, "description": "Paint labour, 2 panels", "material": "labour", "qty": 4, "rate": 1100, "amount": 4400},
]


def test_case1_assessment_numbers():
    calc = rules.assess_lines(CASE1_LINES, vehicle_age_months=13, engine_cc=1197)
    assert calc["gross"] == 25950
    assert calc["gross_gst"] == 4671
    assert calc["gross_total"] == 30621
    assert calc["depreciation"] == 8025            # 50% on plastic, nylon and paint material; labour 0%
    assert calc["gst_on_net"] == 3226.5            # 18% on 17,925
    assert calc["standard_deductible"] == 1000     # 1197 cc
    assert calc["insurer_share"] == 20151.5
    assert calc["customer_share"] == 10469.5
    assert calc["insurer_share"] + calc["customer_share"] == calc["gross_total"]
    assert calc["gross_total"] <= 50000            # digital review route and the handler's limit both hold


def test_assessment_zero_dep_and_voluntary_deductible():
    calc = rules.assess_lines(CASE1_LINES, vehicle_age_months=13, engine_cc=1600, zero_dep=True,
                              voluntary_deductible=2500)
    assert calc["depreciation"] == 0
    assert calc["insurer_share"] == 30621 - 2000 - 2500


def test_metal_part_depreciates_by_age():
    line = [{"line_id": "L1", "kind": "part", "part_id": "P-004", "description": "Bonnet", "material": "metal", "amount": 10000}]
    assert rules.assess_lines(line, vehicle_age_months=13, engine_cc=1197)["depreciation"] == 1000   # 10%


def test_estimate_totals():
    assert rules.estimate_totals(CASE1_LINES) == {"subtotal": 25950.0, "gst": 4671.0, "total": 30621.0}


def test_policy_in_force_and_dl():
    assert rules.policy_in_force(date(2026, 6, 1), date(2026, 1, 1), date(2026, 12, 31))
    assert not rules.policy_in_force(date(2027, 1, 1), date(2026, 1, 1), date(2026, 12, 31))
    assert rules.dl_valid_on(date(2026, 6, 1), date(2030, 1, 1), date(2019, 1, 1))
    assert not rules.dl_valid_on(date(2026, 6, 1), date(2026, 5, 31))
    assert not rules.dl_valid_on(date(2026, 6, 1), None)


def test_late_intimation_flag():
    loss = datetime(2026, 6, 1, 12, 0, tzinfo=IST)
    assert not rules.late_intimation(loss, loss + timedelta(hours=24))
    assert rules.late_intimation(loss, loss + timedelta(hours=25))


@pytest.mark.parametrize("hhmm,night", [("21:59", False), ("22:00", True), ("02:30", True), ("04:59", True), ("05:00", False), ("12:00", False)])
def test_night_window(hhmm, night):
    assert rules.is_night(time.fromisoformat(hhmm)) is night


def _signals(**over):
    loss = datetime(2026, 6, 1, 12, 0, tzinfo=IST)
    facts = dict(claim_type="od", loss_at=loss, intimated_at=loss + timedelta(hours=2),
                 policy_start=date(2026, 1, 1), iib_claim_dates=[], estimate=30621, idv=520000,
                 single_vehicle=True)
    facts.update(over)
    return rules.fraud_signals(**facts)


def test_case1_facts_raise_no_signals():
    assert _signals() == []


def test_each_signal_fires():
    loss = datetime(2026, 6, 1, 12, 0, tzinfo=IST)
    assert _signals(policy_start=date(2026, 5, 20)) == ["early_loss"]
    assert _signals(intimated_at=loss + timedelta(days=3)) == ["late_intimation_1_7d"]
    assert _signals(intimated_at=loss + timedelta(days=8)) == ["late_intimation_7d"]
    assert _signals(iib_claim_dates=[date(2026, 3, 1), date(2025, 9, 1)]) == ["iib_repeat_claims"]
    assert _signals(iib_claim_dates=[date(2026, 3, 1), date(2025, 1, 1)]) == []
    assert _signals(estimate=400000) == ["high_estimate_ratio"]
    assert _signals(loss_at=datetime(2026, 6, 1, 23, 30, tzinfo=IST),
                    intimated_at=datetime(2026, 6, 2, 1, 0, tzinfo=IST)) == ["night_single_vehicle"]
    assert _signals(loss_at=datetime(2026, 6, 1, 23, 30, tzinfo=IST),
                    intimated_at=datetime(2026, 6, 2, 1, 0, tzinfo=IST), single_vehicle=False) == []


def test_compare_estimate_flags_mismatches():
    findings = [
        {"part_id": "P-001", "part": "Front bumper", "action": "replace"},
        {"part_id": "P-003", "part": "Front bumper grille", "action": "replace"},
        {"part_id": "P-004", "part": "Bonnet", "action": "repair"},
    ]
    rows = rules.compare_estimate(findings, CASE1_LINES)
    flagged = {r["part_id"]: r["issue"] for r in rows if not r["ok"]}
    assert flagged == {"P-058": "Replaced in the estimate but not in the damage findings"}
    rows = rules.compare_estimate(findings + [{"part_id": "P-027", "part": "Headlamp", "action": "replace"}],
                                  CASE1_LINES[1:])
    flagged = {r["part_id"]: r["issue"] for r in rows if not r["ok"]}
    assert flagged["P-001"] == "Findings say replace, no part line in the estimate"
    assert flagged["P-027"] == "Findings say replace, no part line in the estimate"


def test_match_invoice():
    assert rules.match_invoice(CASE1_LINES, CASE1_LINES) == []
    over = [dict(CASE1_LINES[0], amount=7000)]
    assert "above the approved" in rules.match_invoice(CASE1_LINES, over)[0]
    extra = [dict(CASE1_LINES[0], line_id="L99")]
    assert "not in the approved scope" in rules.match_invoice(CASE1_LINES, extra)[0]


def test_checklist_metadata():
    docs = {d["id"]: d for d in rules.mandatory_documents("od")}
    assert docs["claim_form"]["satisfied_by"] == "fnol"
    assert docs["policy"]["satisfied_by"] == "pas"
    assert docs["id_address"]["satisfied_by"] == "dl"
    assert docs["estimate"]["satisfied_by"] == "garage_estimate"
    assert "satisfied_by" not in docs["rc"]
