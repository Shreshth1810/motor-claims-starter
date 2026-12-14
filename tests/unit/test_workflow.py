import pytest

from src.core import store
from src.core.workflow import (
    MissingDetail, RoleNotAllowed, TransitionNotAllowed, UnknownRole, UnknownStatus, Workflow, get_workflow,
    transition,
)


@pytest.fixture
def wf() -> Workflow:
    return get_workflow()


@pytest.fixture
def claim(wf):
    return wf.open_claim({"claim_type": "od", "channel": "app"}, "customer", "Rohan Mehta")


def test_flow_has_15_main_and_2_side_statuses(wf):
    side = [k for k, v in wf.statuses.items() if v.get("side")]
    assert sorted(side) == ["rejected", "reopened"]
    assert len(wf.statuses) - len(side) == 15
    assert len(wf.roles) == 8
    assert len(wf.stages) == 10


def test_open_claim_starts_intimated_with_created_event(wf, claim):
    assert claim["status"] == "intimated"
    assert claim["stage"] == "Intake"
    assert claim["id"].startswith("INT-")
    assert claim["claim_no"] is None
    events = store.list_events(claim["id"])
    assert len(events) == 1
    assert events[0]["kind"] == "created"
    assert events[0]["to_status"] == "intimated"


def test_allowed_transition_moves_claim_and_writes_event(claim):
    moved = transition(claim["id"], "registered", "customer_service", "Anita Fernandes", {"note": "verified"})
    assert moved["status"] == "registered"
    assert moved["stage"] == "Registration"
    ev = store.list_events(claim["id"])[-1]
    assert ev["kind"] == "status_change"
    assert (ev["from_status"], ev["to_status"]) == ("intimated", "registered")
    assert (ev["actor_role"], ev["actor_name"]) == ("customer_service", "Anita Fernandes")
    assert ev["detail"] == {"note": "verified"}


def test_transition_not_in_flow_is_refused(claim):
    with pytest.raises(TransitionNotAllowed):
        transition(claim["id"], "settled", "claims_ops", "Rahul Verma")
    assert store.get_claim(claim["id"])["status"] == "intimated"
    assert len(store.list_events(claim["id"])) == 1


def test_wrong_role_is_refused(claim):
    with pytest.raises(RoleNotAllowed):
        transition(claim["id"], "registered", "garage", "Speedline Motors")
    assert store.get_claim(claim["id"])["status"] == "intimated"


def test_system_actor_only_on_auto_transitions(claim):
    moved = transition(claim["id"], "registered", "system", "auto-verify")
    assert moved["status"] == "registered"
    with pytest.raises(RoleNotAllowed):
        transition(claim["id"], "evidence_pending", "system", "auto")


def test_unknown_status_and_role(claim):
    with pytest.raises(UnknownStatus):
        transition(claim["id"], "teleported", "claims_ops", "x")
    with pytest.raises(UnknownRole):
        transition(claim["id"], "registered", "ceo", "x")


def _walk_to_triage(claim_id):
    transition(claim_id, "registered", "claims_ops", "Rahul Verma")
    transition(claim_id, "evidence_pending", "claims_ops", "Rahul Verma")
    transition(claim_id, "under_triage", "customer", "Rohan Mehta")


def test_rejection_needs_reason_and_rule(claim):
    _walk_to_triage(claim["id"])
    with pytest.raises(MissingDetail):
        transition(claim["id"], "rejected", "claims_ops", "Rahul Verma", {"reason": "DL expired"})
    rejected = transition(claim["id"], "rejected", "claims_ops", "Rahul Verma",
                          {"reason": "DL expired before the loss date", "rule": "invalid_dl"})
    assert rejected["status"] == "rejected"
    assert rejected["rejection"]["rule"] == "invalid_dl"
    closed = transition(claim["id"], "closed", "claims_ops", "Rahul Verma")
    assert closed["status"] == "closed"


def test_save_claim_cannot_change_status(claim):
    claim["status"] = "settled"
    with pytest.raises(store.StoreError):
        store.save_claim(claim)


def test_events_are_append_only(claim):
    import sqlite3
    with pytest.raises(sqlite3.DatabaseError):
        with store.connect() as conn:
            conn.execute("DELETE FROM claim_events")


def test_allowed_targets_drive_action_bar(wf):
    assert wf.allowed_targets("under_triage", "claims_ops") == ["in_review", "evidence_pending", "rejected"]
    assert wf.allowed_targets("under_triage", "garage") == []
    assert wf.allowed_targets("scope_approved", "garage") == ["repair_in_progress"]
