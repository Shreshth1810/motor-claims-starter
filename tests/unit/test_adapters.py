import re

import pytest

from src.adapters import AdapterError, get_bank, get_cms, get_iib, get_pas
from src.core import store, timeutil


def test_seed_counts(seeded):
    assert len(store.list_rows("policies")) == 25
    assert len(store.list_rows("vehicles")) == 25
    assert len(store.list_rows("garages")) == 6
    assert sum(1 for g in store.list_rows("garages") if not g["network"]) == 1
    assert len(store.list_rows("surveyors")) == 6
    assert len(store.list_rows("parts_catalogue")) >= 55
    roles = {u["role"] for u in store.list_rows("users")}
    assert len(roles) == 8
    rates = [g["labour_rate_per_hour"] for g in store.list_rows("garages")]
    assert min(rates) == 600 and max(rates) == 1200


def test_seed_dates_are_relative_to_today(seeded):
    today = timeutil.today().isoformat()
    in_force = [p for p in store.list_rows("policies") if p["start_date"] <= today <= p["end_date"]]
    assert len(in_force) == 24                            # one lapsed policy for Case 4
    expired = [s for s in store.list_rows("surveyors") if s["licence_expiry"] < today]
    assert [s["id"] for s in expired] == ["S-02"]


@pytest.mark.parametrize("kwargs", [
    {"vehicle_no": "mh02dn4521"}, {"vehicle_no": "MH 02 DN 4521"}, {"mobile": "+91 98765 01001"},
    {"policy_no": "PCP-2611001"},
])
def test_pas_find_policy(seeded, kwargs):
    policy = get_pas().find_policy(**kwargs)
    assert policy["policy_no"] == "PCP-2611001"
    assert policy["vehicle"]["make"] == "Maruti Suzuki"
    assert policy["vehicle"]["engine_cc"] == 1197


def test_pas_not_found_and_bad_query(seeded):
    assert get_pas().find_policy(vehicle_no="XX 00 ZZ 0000") is None
    with pytest.raises(AdapterError):
        get_pas().find_policy()
    with pytest.raises(AdapterError):
        get_pas().find_policy(vehicle_no="MH02DN4521", mobile="9876501001")


def test_pas_update_ncb(seeded):
    updated = get_pas().update_ncb("PCP-2611001", 0)
    assert updated["renewal_ncb_pct"] == 0
    assert updated["ncb_history"][-1]["to"] == 0
    with pytest.raises(AdapterError):
        get_pas().update_ncb("PCP-2611001", 30)


def test_cms_claim_numbers(seeded):
    cms = get_cms()
    first = cms.create_claim(claim_id="INT-1", policy_no="PCP-2611001", vehicle_no="MH 02 DN 4521",
                             claim_type="od", loss_datetime="2026-12-10T10:00:00+05:30")
    second = cms.create_claim(claim_id="INT-2", policy_no="PCP-2611002", vehicle_no="MH 12 KP 7788",
                              claim_type="od", loss_datetime="2026-12-11T10:00:00+05:30")
    assert re.fullmatch(r"MC-\d{4}-\d{6}", first)
    assert int(second[-6:]) == int(first[-6:]) + 1
    assert first.split("-")[1] == str(timeutil.now().year)
    again = cms.create_claim(claim_id="INT-1", policy_no="PCP-2611001", vehicle_no="MH 02 DN 4521",
                             claim_type="od", loss_datetime="2026-12-10T10:00:00+05:30")
    assert again == first
    assert cms.get_claim(first)["status"] == "open"
    assert cms.update_status(first, "closed")["status"] == "closed"


def test_iib_history(seeded):
    iib = get_iib()
    assert len(iib.history("MH 12 RT 6654")) == 3
    assert len(iib.history("MH 14 GH 2234")) == 2
    assert iib.history("MH 02 DN 4521") == []
    vehicles = {r["vehicle_no"] for r in store.list_rows("iib_history")}
    assert len(vehicles) == 8


def _pay(bank, amount=25_000):
    return bank.pay(claim_id="INT-1", payee_type="garage", payee_name="Speedline Motors",
                    account_no="50200011223301", ifsc="MOCK0000101", amount=amount)


def test_bank_settles_by_default(seeded):
    bank = get_bank()
    payment = _pay(bank)
    assert payment["status"] == "settled"
    assert payment["txn_ref"].startswith("MBK")
    assert bank.get_payment(payment["txn_ref"])["amount"] == 25_000


@pytest.mark.parametrize("outcome", ["pending", "failed", "returned"])
def test_bank_forced_outcome_is_one_shot(seeded, outcome):
    bank = get_bank()
    bank.set_next_outcome(outcome)
    assert _pay(bank)["status"] == outcome
    assert _pay(bank)["status"] == "settled"


def test_bank_rejects_bad_input(seeded):
    bank = get_bank()
    with pytest.raises(AdapterError):
        bank.set_next_outcome("vanished")
    with pytest.raises(AdapterError):
        _pay(bank, amount=0)


def test_channels_send_and_filter(seeded):
    from src.adapters import get_channels
    ch = get_channels()
    a = ch.send(claim_id="INT-A", to_name="A", to_mobile="1", channel="sms", subject="s", body="b")
    ch.send(claim_id="INT-B", to_name="B", to_mobile="2", channel="email", subject="s", body="b")
    assert re.fullmatch(r"MSG-\d{6}", a["id"])
    assert [m["id"] for m in ch.messages_for("INT-A")] == [a["id"]]
    with pytest.raises(AdapterError):
        ch.send(claim_id="INT-A", to_name="A", to_mobile="1", channel="pigeon", subject="s", body="b")
