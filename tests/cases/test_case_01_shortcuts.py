"""Case 1 through the claims operations shortcuts: the combined buttons (accept the AI and decide in one click)
and the AI steps that then run on their own. The same claim reaches Closed with the same shares as the
step-by-step path, with far fewer clicks for claims ops, and every AI result is still accepted in a named
person's name. When an automatic AI run fails, the claim stays put and the manual button comes back.
"""
import pytest
import yaml
from fastapi.testclient import TestClient

from src.adapters import get_pas
from src.ai.provider import ProviderError
from src.api.app import app
from src.core import store, timeutil
from src.core.config import ROOT
from src.core.seeding import load_all
from src.services import triage
from src.services.identity import split_name
from tests.cases.helpers import JPEG, Session, frozen_now, tiny_jpeg

EX = yaml.safe_load((ROOT / "data" / "samples" / "examples.yaml").read_text(encoding="utf-8"))["examples"][0]


@pytest.fixture
def s(db, monkeypatch):
    frozen = frozen_now()
    monkeypatch.setattr(timeutil, "now", lambda: frozen)
    load_all()
    with TestClient(app) as client:
        yield Session(client)


class OpsCounter:
    """Counts the claims ops clicks (POSTs) made through the session."""

    def __init__(self, s: Session):
        self.s, self.n = s, 0

    def post(self, url: str, json: dict | None = None, ok: bool = True):
        self.n += 1
        return self.s.post(url, json, ok=ok)


def _report(s: Session) -> str:
    """Rohan signs in, reports the accident with photos, RC, DL and video. Returns the claim id (Registered)."""
    policy = get_pas().find_policy(vehicle_no=EX["vehicle_no"])
    first, last = split_name(EX["customer"])
    s.post("/api/session/customer", {"first_name": first, "last_name": last, "mobile": policy["mobile"]})
    up = s.upload("/api/fnol/upload", "damage.jpg", tiny_jpeg(), JPEG)
    turns = [{"speaker": "customer", "text": EX["message"]}]
    r1 = s.post("/api/fnol/chat", {"fnol_id": up["fnol_id"], "turns": turns, "files": [up["file"]]})
    turns += [{"speaker": "assistant", "text": r1["result"]["output"]["reply"]},
              {"speaker": "customer", "text": EX["follow_up"]}]
    r2 = s.post("/api/fnol/chat", {"fnol_id": up["fnol_id"], "turns": turns})
    s.fnol_documents(up["fnol_id"])
    claim = s.post("/api/fnol/confirm", {"fnol_id": up["fnol_id"], "ai_result_ids": [r1["result"]["id"], r2["result"]["id"]],
                                         "fields": r2["result"]["output"]["extracted"], "garage_id": "G-01"})
    assert claim["status"] == "registered"
    return claim["id"]


def _estimate(s: Session, cid: str) -> None:
    s.as_role("garage")
    s.post(f"/api/claims/{cid}/estimate", {"lines": EX["estimate"]})
    s.as_role("claims_ops")


def _accepted_by(result_id: str) -> str | None:
    r = store.get_ai_result(result_id)
    return r["decided_by"] if r and r["decision"] == "accepted" else None


def test_case1_with_the_combined_buttons(s):
    cid = _report(s)
    s.as_role("claims_ops")
    ops = OpsCounter(s)
    page = s.c.get(f"/claims/{cid}").text
    assert "Accept all 4 document checks and register" in page and "Accept all 4 passing checks" in page
    assert "bottom bar: Accept all and register" in page

    claim = ops.post(f"/api/claims/{cid}/shortcut/register")
    assert claim["status"] == "evidence_pending" and claim["claim_no"]
    assert all(d["decision"] == "accepted" for d in claim["documents"])
    assert all(_accepted_by(d["ai_result_id"]) for d in claim["documents"])

    _estimate(s, cid)
    claim = ops.post(f"/api/claims/{cid}/shortcut/triage")
    # Triage ran by itself: a result is waiting, the status moved only because a person sent it to triage.
    assert claim["status"] == "under_triage" and claim["triage"]["route"]["routes"] == ["digital"]
    ai = store.get_ai_result(claim["triage"]["ai_result_id"])
    assert ai["decision"] is None
    assert "Accept AI risk explanation and route: digital" in s.c.get(f"/claims/{cid}").text

    claim = ops.post(f"/api/claims/{cid}/shortcut/route")
    assert claim["status"] == "in_review" and _accepted_by(claim["triage"]["ai_result_id"])
    route = next(r for r in claim["review"]["routes"] if r["route"] == "digital")
    assert route["ai_result_id"] and route["suggested_findings"]       # damage analysis ran by itself
    page = s.c.get(f"/claims/{cid}").text
    assert "Accept parts list and approve repair scope (Gate 1, insurer pays" in page

    claim = ops.post(f"/api/claims/{cid}/shortcut/scope")
    assert claim["status"] == "scope_approved"
    assert (claim["scope"]["insurer_share"], claim["scope"]["customer_share"]) == (
        EX["expected"]["insurer_share"], EX["expected"]["customer_share"])

    s.as_role("garage")
    s.post(f"/api/claims/{cid}/repair/start")
    for doc_type, name in [("invoice", "invoice.jpg"), ("job_card", "jobcard.jpg"), ("completion_photos", "done.jpg")]:
        s.upload(f"/api/claims/{cid}/documents", name, tiny_jpeg((30, 120, 30)), JPEG, doc_type=doc_type)
    s.post(f"/api/claims/{cid}/invoice", {})
    s.as_role("claims_ops")
    claim = ops.post(f"/api/claims/{cid}/shortcut/adjudication")
    assert claim["status"] == "in_adjudication" and claim["adjudication"]["ai_result_id"]   # summary ran by itself

    claim = ops.post(f"/api/claims/{cid}/shortcut/approve")
    assert claim["status"] == "payment_in_progress"
    assert claim["decision"]["authority_level"] == "handler"
    assert _accepted_by(claim["adjudication"]["ai_result_id"])
    pay = claim["payments"][-1]                                          # payment prepared by itself
    assert pay["status"] == "prepared" and pay["amount"] == EX["expected"]["insurer_share"]

    s.as_role("finance")
    for action in ("verify", "authorise", "issue"):
        pay = s.post(f"/api/claims/{cid}/payments/{pay['id']}/{action}")
    assert s.post(f"/api/claims/{cid}/payments/{pay['id']}/reconcile")["status"] == "settled"
    s.as_role("claims_ops")
    assert ops.post(f"/api/claims/{cid}/close")["status"] == "closed"
    assert ops.n == 7, ops.n          # was 19 clicks with the single-step buttons
    s.screens_render(cid, "claims_ops", customer_user=EX["user_id"])


def test_accept_all_leaves_failing_documents_for_review(s, monkeypatch):
    cid = _report(s)
    s.as_role("claims_ops")
    claim = s.get(f"/api/claims/{cid}")["claim"]
    dl = next(d for d in claim["documents"] if d["doc_type"] == "dl")
    # Make the DL check a failing one that nobody has decided yet.
    doc = store.get_claim(cid)
    for d in doc["documents"]:
        if d["id"] == dl["id"]:
            d["verdict"] = "fail"
    store.save_claim(doc)

    page = s.c.get(f"/claims/{cid}").text
    assert "Accept all 3 passing checks" in page and "Failing ones stay for you" in page
    assert s.c.post(f"/api/claims/{cid}/shortcut/register").status_code == 409
    out = s.post(f"/api/claims/{cid}/documents/accept-all")
    assert len(out["accepted"]) == 3 and out["left_for_review"] == [dl["id"]]
    claim = s.get(f"/api/claims/{cid}")["claim"]
    assert next(d for d in claim["documents"] if d["id"] == dl["id"])["decision"] is None
    assert claim["status"] == "registered"
    assert s.c.post(f"/api/claims/{cid}/documents/accept-all").status_code == 409   # nothing passing left
    s.as_role("garage")
    assert s.c.post(f"/api/claims/{cid}/documents/accept-all").status_code in (403, 404)


def test_a_failed_automatic_ai_run_brings_back_the_manual_button(s, monkeypatch):
    cid = _report(s)
    s.as_role("claims_ops")
    s.post(f"/api/claims/{cid}/shortcut/register")
    _estimate(s, cid)

    def down(*_a, **_k):
        raise ProviderError("AI provider unavailable")
    real_run = triage.run
    monkeypatch.setattr(triage, "run", down)
    claim = s.post(f"/api/claims/{cid}/shortcut/triage")
    assert claim["status"] == "under_triage" and not claim.get("triage")
    events = store.list_events(cid)
    assert any(e["kind"] == "auto_step_skipped" and e["detail"]["step"] == "triage" for e in events)
    page = s.c.get(f"/claims/{cid}").text
    assert "Run triage (rules + AI explanation)" in page
    monkeypatch.setattr(triage, "run", real_run)
    tri = s.post(f"/api/claims/{cid}/triage/run")
    assert tri["route"]["routes"] == ["digital"]


def test_gate2_shortcut_refuses_outside_authority_before_accepting(s, monkeypatch):
    cid = _report(s)
    s.as_role("claims_ops")
    s.post(f"/api/claims/{cid}/shortcut/register")
    _estimate(s, cid)
    s.post(f"/api/claims/{cid}/shortcut/triage")
    s.post(f"/api/claims/{cid}/shortcut/route")
    s.post(f"/api/claims/{cid}/shortcut/scope")
    s.as_role("garage")
    s.post(f"/api/claims/{cid}/repair/start")
    for doc_type, name in [("invoice", "invoice.jpg"), ("job_card", "jobcard.jpg"), ("completion_photos", "done.jpg")]:
        s.upload(f"/api/claims/{cid}/documents", name, tiny_jpeg((30, 120, 30)), JPEG, doc_type=doc_type)
    s.post(f"/api/claims/{cid}/invoice", {})
    s.as_role("claims_ops")
    claim = s.post(f"/api/claims/{cid}/shortcut/adjudication")

    from src.core import rules
    monkeypatch.setattr(rules, "can_approve", lambda level, amount: False)
    r = s.c.post(f"/api/claims/{cid}/shortcut/approve")
    assert r.status_code == 409 and "authority" in r.json()["detail"]
    claim = s.get(f"/api/claims/{cid}")["claim"]
    assert claim["status"] == "in_adjudication"
    assert store.get_ai_result(claim["adjudication"]["ai_result_id"])["decision"] is None   # nothing accepted
    assert "Outside your approval authority" in s.c.get(f"/claims/{cid}").text or "Above your limit" in s.c.get(f"/claims/{cid}").text


def test_a_replaced_rc_is_not_offered_or_blocking(s):
    cid = _report(s)
    first_rc = next(d for d in store.get_claim(cid)["documents"] if d["doc_type"] == "rc")
    doc = store.get_claim(cid)                                   # the first RC failed its check...
    for d in doc["documents"]:
        if d["id"] == first_rc["id"]:
            d["verdict"] = "fail"
    store.save_claim(doc)
    s.as_role("customer", EX["user_id"])                         # ...and the customer replaced it before ops looked
    s.upload(f"/api/claims/{cid}/documents", "rc2.jpg", tiny_jpeg(), JPEG, doc_type="rc")
    s.as_role("claims_ops")
    page = s.c.get(f"/claims/{cid}").text
    assert "Accept all 4 document checks and register" in page and "Failing ones stay for you" not in page
    claim = s.post(f"/api/claims/{cid}/shortcut/register")
    assert claim["status"] == "evidence_pending"
    old = next(d for d in claim["documents"] if d["id"] == first_rc["id"])
    assert old["decision"] is None                               # the replaced file was not accepted in anyone's name
