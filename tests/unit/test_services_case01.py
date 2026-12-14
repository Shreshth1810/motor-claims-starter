"""Case 1 service rules: the refusals that keep humans in charge and the money safe."""
from datetime import timedelta

import pytest

from src.ai import tasks
from src.core import store, timeutil
from src.core.seeding import load_all
from src.services import (adjudication, assessment, decisions, evidence, intake, payment, registration, review,
                          triage)
from src.services.common import Actor, Conflict, Forbidden, NotFound, ServiceError
from tests.cases.helpers import JPEG, frozen_now, tiny_jpeg, tiny_mp4
from tests.cases.test_case_01_happy_path import ESTIMATE


def _user(uid: str) -> Actor:
    u = store.get_row("users", uid)
    return Actor(u["role"], u["name"], u)


@pytest.fixture
def env(db, monkeypatch):
    frozen = frozen_now()
    monkeypatch.setattr(timeutil, "now", lambda: frozen)
    load_all()
    return {"customer": _user("U-CUST"), "ops": _user("U-OPS"), "garage": _user("U-GARAGE"), "finance": _user("U-FIN")}


def _fnol(env, **overrides) -> tuple[str, list[str], dict]:
    c = env["customer"]
    r1 = intake.chat(c, [{"speaker": "customer", "text": "I hit a divider"}])
    r2 = intake.chat(c, [{"speaker": "customer", "text": "a"}, {"speaker": "customer", "text": "b"}], r1["fnol_id"])
    fields = {**r2["result"]["output"]["extracted"], **overrides}
    return r1["fnol_id"], [r1["result"]["id"], r2["result"]["id"]], fields


def _registered(env) -> str:
    fnol_id, ids, fields = _fnol(env)
    claim = intake.confirm(env["customer"], fnol_id, ids, fields, "G-01")
    registration.register(env["ops"], claim["id"], by="vehicle_no")
    return claim["id"]


def _upload_all(env, cid):
    for doc_type, name, data, mime in [("rc", "rc.jpg", tiny_jpeg(), JPEG), ("dl", "dl.jpg", tiny_jpeg(), JPEG),
                                       ("damage_photos", "w.mp4", tiny_mp4(), "video/mp4")]:
        evidence.upload(env["customer"], cid, doc_type, name, data, mime)
    assessment.submit_estimate(env["garage"], cid, ESTIMATE)


def _accept_docs(env, cid):
    for d in store.get_claim(cid)["documents"]:
        decisions.decide(env["ops"], d["ai_result_id"], "accepted")


def _to_adjudication(env) -> str:
    cid = _registered(env)
    _upload_all(env, cid)
    _accept_docs(env, cid)
    ops = env["ops"]
    evidence.complete(ops, cid)
    tri = triage.run(ops, cid)
    decisions.decide(ops, tri["ai_result_id"], "accepted")
    triage.confirm(ops, cid, "od", ["digital"])
    route = review.analyse(ops, cid)
    review.submit_findings(ops, cid, [{k: f[k] for k in ("part_id", "action", "severity")}
                                      for f in route["suggested_findings"]])
    assessment.approve_scope(ops, cid)
    assessment.start_repair(env["garage"], cid)
    for t in ("invoice", "job_card", "completion_photos"):
        evidence.upload(env["garage"], cid, t, f"{t}.jpg", tiny_jpeg(), JPEG)
    assessment.submit_invoice(env["garage"], cid)
    assessment.match_invoice(ops, cid)
    adjudication.send(ops, cid)
    summ = adjudication.summary(ops, cid)
    decisions.decide(ops, summ["id"], "accepted")
    return cid


def _to_payment(env) -> str:
    cid = _to_adjudication(env)
    adjudication.decide(env["ops"], cid, "approve")
    return cid


# --- intake -----------------------------------------------------------------------------------------

def test_injury_or_third_party_is_refused(env):
    fnol_id, ids, fields = _fnol(env, injuries=True)
    with pytest.raises(Conflict):
        intake.confirm(env["customer"], fnol_id, ids, fields, "G-01")


def test_non_network_garage_is_refused(env):
    fnol_id, ids, fields = _fnol(env)
    with pytest.raises(Conflict):
        intake.confirm(env["customer"], fnol_id, ids, fields, "G-06")


def test_future_loss_date_is_refused(env):
    tomorrow = (timeutil.now() + timedelta(days=1)).date().isoformat()
    fnol_id, ids, fields = _fnol(env, loss_date=tomorrow)
    with pytest.raises(ServiceError):
        intake.confirm(env["customer"], fnol_id, ids, fields, "G-01")


def test_chat_results_cannot_be_reused(env):
    fnol_id, ids, fields = _fnol(env)
    intake.confirm(env["customer"], fnol_id, ids, fields, "G-01")
    with pytest.raises(Conflict):
        intake.confirm(env["customer"], fnol_id, ids, fields, "G-01")


# --- who may see and touch a claim ------------------------------------------------------------------

def test_other_customer_cannot_see_claim(env):
    cid = _registered(env)
    stranger = Actor("customer", "Priya Nair", {"linked": {"policy_no": "PCP-2611002"}})
    with pytest.raises((Forbidden, NotFound)):
        evidence.upload(stranger, cid, "rc", "rc.jpg", tiny_jpeg(), JPEG)


def test_other_garage_cannot_submit_estimate(env):
    cid = _registered(env)
    other = Actor("garage", "Capital Car Care", {"linked": {"garage_id": "G-02"}})
    with pytest.raises((Forbidden, NotFound, Conflict)):
        assessment.submit_estimate(other, cid, ESTIMATE)


def test_garage_cannot_upload_customer_documents(env):
    cid = _registered(env)
    with pytest.raises((Forbidden, ServiceError)):
        evidence.upload(env["garage"], cid, "rc", "rc.jpg", tiny_jpeg(), JPEG)


def test_upload_size_limit(env, monkeypatch):
    cid = _registered(env)
    monkeypatch.setattr("src.services.common.max_upload_bytes", lambda: 10)
    with pytest.raises(ServiceError):
        evidence.upload(env["customer"], cid, "rc", "rc.jpg", tiny_jpeg(), JPEG)


# --- AI recommends, humans decide ---------------------------------------------------------------------

def test_evidence_incomplete_until_checks_accepted(env):
    cid = _registered(env)
    _upload_all(env, cid)
    with pytest.raises(Conflict):
        evidence.complete(env["ops"], cid)
    _accept_docs(env, cid)
    assert evidence.complete(env["ops"], cid)["status"] == "under_triage"


def test_override_needs_a_note(env):
    cid = _registered(env)
    _upload_all(env, cid)
    rid = store.get_claim(cid)["documents"][0]["ai_result_id"]
    with pytest.raises(ServiceError):
        decisions.decide(env["ops"], rid, "overridden", corrected={"verdict": "fail"})
    decisions.decide(env["ops"], rid, "overridden", note="Photo is of a different car", corrected={"verdict": "fail"})
    assert store.get_claim(cid)["documents"][0]["verdict"] == "fail"


def test_customer_cannot_decide_ops_ai_results(env):
    cid = _registered(env)
    _upload_all(env, cid)
    rid = store.get_claim(cid)["documents"][0]["ai_result_id"]
    with pytest.raises(Forbidden):
        decisions.decide(env["customer"], rid, "accepted")


def test_triage_refused_until_ai_explanation_decided(env):
    cid = _registered(env)
    _upload_all(env, cid)
    _accept_docs(env, cid)
    evidence.complete(env["ops"], cid)
    triage.run(env["ops"], cid)
    with pytest.raises(Conflict):
        triage.confirm(env["ops"], cid, "od", ["digital"])
    assert store.get_claim(cid)["status"] == "under_triage"


def test_expired_dl_fails_the_rule_check(env, monkeypatch):
    real = tasks.check_document

    def expired(inp, **kw):
        result = real(inp, **kw)
        if inp["expected_doc_type"] == "dl":
            for f in result["output"]["extracted_fields"]:
                if f["name"] == "valid_to":
                    f["value"] = (timeutil.now() - timedelta(days=30)).date().isoformat()
        return result

    monkeypatch.setattr(evidence.tasks, "check_document", expired)
    cid = _registered(env)
    doc = evidence.upload(env["customer"], cid, "dl", "dl.jpg", tiny_jpeg(), JPEG)
    assert doc["rule_checks"][0]["rule"] == "dl_valid_on_loss_date" and doc["rule_checks"][0]["passed"] is False
    decisions.decide(env["ops"], doc["ai_result_id"], "accepted")
    dl = next(d for d in store.get_claim(cid)["documents"] if d["doc_type"] == "dl")
    assert dl["verdict"] == "fail"


# --- money ------------------------------------------------------------------------------------------

def test_gate1_mismatch_needs_a_note(env):
    cid = _registered(env)
    _upload_all(env, cid)
    _accept_docs(env, cid)
    ops = env["ops"]
    evidence.complete(ops, cid)
    tri = triage.run(ops, cid)
    decisions.decide(ops, tri["ai_result_id"], "accepted")
    triage.confirm(ops, cid, "od", ["digital"])
    review.analyse(ops, cid)
    # Ops records only the bumper: the grille line and paint for the bonnet no longer match findings.
    review.submit_findings(ops, cid, [{"part_id": "P-001", "action": "replace", "severity": "moderate"}])
    with pytest.raises(Conflict):
        assessment.approve_scope(ops, cid)
    assert assessment.approve_scope(ops, cid, note="Grille damage seen on the video")["status"] == "scope_approved"


def test_maker_checker_on_payment(env):
    cid = _to_payment(env)
    pay = payment.prepare(env["ops"], cid)
    same_person = Actor("finance", env["ops"].name, env["finance"].user)
    with pytest.raises(Forbidden):
        payment.verify(same_person, cid, pay["id"])
    assert payment.verify(env["finance"], cid, pay["id"])["status"] == "verified"


def test_finance_authority_limit(env):
    cid = _to_payment(env)
    pay = payment.prepare(env["ops"], cid)
    payment.verify(env["finance"], cid, pay["id"])
    low = Actor("finance", "Junior Clerk", {**env["finance"].user, "authority_limit": 10000})
    with pytest.raises(Conflict):
        payment.authorise(low, cid, pay["id"])


def test_only_one_live_payment(env):
    cid = _to_payment(env)
    payment.prepare(env["ops"], cid)
    with pytest.raises(Conflict):
        payment.prepare(env["ops"], cid)


def test_handler_limit_at_gate2(env):
    cid = _to_adjudication(env)
    claim = store.get_claim(cid)
    claim["assessment"]["assessed_net"] = 75000.0      # above the handler's Rs 50,000
    store.save_claim(claim)
    with pytest.raises(Conflict):
        adjudication.decide(env["ops"], cid, "approve")
    senior = _user("U-OPS-SR")
    assert adjudication.decide(senior, cid, "approve")["decision"]["authority_level"] == "senior_handler"
