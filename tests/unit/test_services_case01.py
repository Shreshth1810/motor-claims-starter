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
    _fnol_docs(env, r1["fnol_id"])
    return r1["fnol_id"], [r1["result"]["id"], r2["result"]["id"]], fields


def _fnol_docs(env, fnol_id, skip=()):
    """The customer uploads RC, DL and a video with the report."""
    for doc_type, name, data, mime in [("rc", "rc.jpg", tiny_jpeg(), JPEG), ("dl", "dl.jpg", tiny_jpeg(), JPEG),
                                       ("damage_photos", "w.mp4", tiny_mp4(), "video/mp4")]:
        if doc_type not in skip:
            intake.upload_document(env["customer"], fnol_id, doc_type, name, data, mime)


def _accept_docs(env, cid):
    for d in store.get_claim(cid)["documents"]:
        if d.get("ai_result_id") and not d.get("decision"):
            decisions.decide(env["ops"], d["ai_result_id"], "accepted")


def _registered(env) -> str:
    fnol_id, ids, fields = _fnol(env)
    claim = intake.confirm(env["customer"], fnol_id, ids, fields, "G-01")
    _accept_docs(env, claim["id"])
    registration.register(env["ops"], claim["id"], by="vehicle_no")
    return claim["id"]


def _upload_all(env, cid):
    """After registration only the garage's estimate is outstanding."""
    assessment.submit_estimate(env["garage"], cid, ESTIMATE)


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

def test_report_refused_until_the_documents_are_uploaded(env):
    c = env["customer"]
    r1 = intake.chat(c, [{"speaker": "customer", "text": "I hit a divider"}])
    r2 = intake.chat(c, [{"speaker": "customer", "text": "a"}, {"speaker": "customer", "text": "b"}], r1["fnol_id"])
    fnol_id, ids = r1["fnol_id"], [r1["result"]["id"], r2["result"]["id"]]
    fields = r2["result"]["output"]["extracted"]
    _fnol_docs(env, fnol_id, skip=("dl", "damage_photos"))
    with pytest.raises(ServiceError, match="Driver's licence"):
        intake.confirm(c, fnol_id, ids, fields, "G-01")
    with pytest.raises(ServiceError):                                   # a video is not a licence
        intake.upload_document(c, fnol_id, "dl", "dl.mp4", tiny_mp4(), "video/mp4")
    _fnol_docs(env, fnol_id, skip=("rc",))
    claim = intake.confirm(c, fnol_id, ids, {**fields, "vehicle_no": "XX 00 XX 0000"}, "G-01")
    assert claim["vehicle"]["reg_no"] == "MH 02 DN 4521"                # the vehicle comes from the signed-in policy
    assert sorted(d["doc_type"] for d in claim["documents"]) == ["damage_photos", "dl", "rc"]


def test_registration_refused_until_documents_verified(env):
    fnol_id, ids, fields = _fnol(env)
    cid = intake.confirm(env["customer"], fnol_id, ids, fields, "G-01")["id"]
    with pytest.raises(Conflict, match="Verify the customer's documents"):
        registration.register(env["ops"], cid, by="vehicle_no")
    _accept_docs(env, cid)
    assert registration.register(env["ops"], cid, by="vehicle_no")["status"] == "evidence_pending"
    with pytest.raises(Conflict):                                       # the garage estimate is still to come
        evidence.complete(env["ops"], cid)
    _upload_all(env, cid)
    assert evidence.complete(env["ops"], cid)["status"] == "under_triage"


def test_override_needs_a_note(env):
    fnol_id, ids, fields = _fnol(env)
    cid = intake.confirm(env["customer"], fnol_id, ids, fields, "G-01")["id"]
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
    fnol_id, ids, fields = _fnol(env)
    cid = intake.confirm(env["customer"], fnol_id, ids, fields, "G-01")["id"]
    doc = next(d for d in store.get_claim(cid)["documents"] if d["doc_type"] == "dl")
    assert doc["rule_checks"][0]["rule"] == "dl_valid_on_loss_date" and doc["rule_checks"][0]["passed"] is False
    _accept_docs(env, cid)
    dl = next(d for d in store.get_claim(cid)["documents"] if d["doc_type"] == "dl")
    assert dl["verdict"] == "fail"
    with pytest.raises(Conflict, match="Driver's licence"):            # not registered with an expired licence
        registration.register(env["ops"], cid, by="vehicle_no")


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


# --- registration -----------------------------------------------------------------------------------

def test_registration_refuses_a_duplicate(env):
    first = _registered(env)
    fnol_id, ids, fields = _fnol(env)
    second = intake.confirm(env["customer"], fnol_id, ids, fields, "G-01")
    found = registration.preview(store.get_claim(second["id"]))
    assert found["duplicates"] == [store.get_claim(first)["claim_no"]]
    with pytest.raises(Conflict):
        registration.register(env["ops"], second["id"], by="vehicle_no")


def test_registration_refuses_loss_outside_cover(env):
    fnol_id, ids, fields = _fnol(env)
    claim = intake.confirm(env["customer"], fnol_id, ids, fields, "G-01")
    doc = store.get_claim(claim["id"])
    doc["loss"]["date"] = (timeutil.now() - timedelta(days=200)).date().isoformat()   # policy started 95 days ago
    store.save_claim(doc)
    assert registration.preview(doc)["in_force"] is False
    with pytest.raises(Conflict):
        registration.register(env["ops"], claim["id"], by="vehicle_no")


def test_registration_lookup_by_mobile_matches_claim(env):
    fnol_id, ids, fields = _fnol(env)
    claim = intake.confirm(env["customer"], fnol_id, ids, fields, "G-01")
    found = registration.preview(store.get_claim(claim["id"]), "mobile", "9876501001")
    assert found["matches_claim"] is True and found["in_force"] is True
    with pytest.raises(ServiceError):
        registration.preview(store.get_claim(claim["id"]), "email")


# --- closure, SLA stamps ------------------------------------------------------------------------------

def test_close_sends_notice_and_resets_ncb(env):
    from src.adapters import get_channels, get_pas
    from src.services import closure
    cid = _to_payment(env)
    pay = payment.prepare(env["ops"], cid)
    for step in (payment.verify, payment.authorise, payment.issue):
        pay = step(env["finance"], cid, pay["id"])
    with pytest.raises(Conflict):
        closure.close(env["ops"], cid)                      # not settled until reconciled
    payment.reconcile(env["finance"], cid, pay["id"])
    claim = closure.close(env["ops"], cid)
    assert claim["status"] == "closed"
    [msg] = get_channels().messages_for(cid)
    assert pay["txn_ref"] in msg["body"] and msg["to_mobile"] == "9876501001"
    assert get_pas().find_policy(policy_no="PCP-2611001")["renewal_ncb_pct"] == 0


def test_sla_stamped_on_every_status_change(env):
    from src.core.workflow import get_workflow
    wf = get_workflow()
    cid = _to_adjudication(env)
    claim = store.get_claim(cid)
    hours = wf.status("in_adjudication").get("sla_hours")
    assert claim["sla"]["status_entered_at"] == timeutil.now().isoformat(timespec="seconds")
    expected = (timeutil.now() + timedelta(hours=hours)).isoformat(timespec="seconds") if hours else None
    assert claim["sla"]["status_due_at"] == expected
    no_sla = next(s for s in wf.statuses if not wf.status(s).get("sla_hours"))
    doc = {"sla": {}}
    wf._stamp_sla(doc, no_sla)
    assert doc["sla"]["status_due_at"] is None


def test_damage_analysis_is_given_catalogue_part_names(env):
    cid = _to_adjudication(env)
    [damage] = [r for r in store.list_ai_results(cid) if r["task"] == "analyse_damage"]
    names = damage["input_refs"]["input"]["catalogue_parts"]
    assert "Front bumper" in names and "Bonnet" in names
    assert not any("Paint material" in n for n in names)
    assert names == sorted(names)


# --- the Next step guide ----------------------------------------------------------------------------------

def _guide_roles(cid):
    from src.api import guide
    return [s["role"] for s in guide.steps_for(store.get_claim(cid))]


def _assert_guide_is_actionable(env, cid):
    """Every staff step the guide names must match a real action for that role right now."""
    from src.api import guide, views
    claim = store.get_claim(cid)
    actors = {"claims_ops": env["ops"], "garage": env["garage"], "finance": env["finance"]}
    for step in guide.steps_for(claim):
        if step["role"] in actors:
            acts = views.actions(claim, actors[step["role"]])
            assert any(a["enabled"] for a in acts) or step["role"] == "claims_ops" and "Documents" in step["href"] \
                or step["role"] == "garage" and claim["status"] == "evidence_pending", (claim["status"], step)


def test_guide_walks_the_whole_case1_journey(env):
    from src.api import guide
    assert [s["role"] for s in guide.steps_for(None)] == ["customer"]
    ops, garage, fin = env["ops"], env["garage"], env["finance"]
    fnol_id, ids, fields = _fnol(env)
    cid = intake.confirm(env["customer"], fnol_id, ids, fields, "G-01")["id"]
    assert _guide_roles(cid) == ["claims_ops"]                                  # verify the documents
    assert "Documents" in guide.steps_for(store.get_claim(cid))[0]["href"]
    _assert_guide_is_actionable(env, cid)
    _accept_docs(env, cid)
    assert "Register claim" in guide.steps_for(store.get_claim(cid))[0]["where"]
    _assert_guide_is_actionable(env, cid)
    registration.register(ops, cid, by="vehicle_no")
    assert _guide_roles(cid) == ["garage"]                                      # the garage comes in now
    _upload_all(env, cid)
    assert "Send to triage" in guide.steps_for(store.get_claim(cid))[0]["where"]
    _assert_guide_is_actionable(env, cid)
    evidence.complete(ops, cid)
    tri = triage.run(ops, cid)
    assert "Accept" in guide.steps_for(store.get_claim(cid))[0]["where"]
    decisions.decide(ops, tri["ai_result_id"], "accepted")
    _assert_guide_is_actionable(env, cid)
    triage.confirm(ops, cid, "od", ["digital"])
    _assert_guide_is_actionable(env, cid)
    route = review.analyse(ops, cid)
    assert guide.steps_for(store.get_claim(cid))[0]["href"].endswith("?tab=Survey")
    review.submit_findings(ops, cid, [{k: f[k] for k in ("part_id", "action", "severity")}
                                      for f in route["suggested_findings"]])
    _assert_guide_is_actionable(env, cid)
    assessment.approve_scope(ops, cid)
    assert _guide_roles(cid) == ["garage"]                                      # start repair
    _assert_guide_is_actionable(env, cid)
    assessment.start_repair(garage, cid)
    assert _guide_roles(cid) == ["garage"] and "Upload" in guide.steps_for(store.get_claim(cid))[0]["what"]
    for t in ("invoice", "job_card", "completion_photos"):
        evidence.upload(garage, cid, t, f"{t}.jpg", tiny_jpeg(), JPEG)
    _assert_guide_is_actionable(env, cid)
    assessment.submit_invoice(garage, cid)
    assert _guide_roles(cid) == ["claims_ops"]                                  # match invoice
    _assert_guide_is_actionable(env, cid)
    assessment.match_invoice(ops, cid)
    adjudication.send(ops, cid)
    summ = adjudication.summary(ops, cid)
    decisions.decide(ops, summ["id"], "accepted")
    _assert_guide_is_actionable(env, cid)
    adjudication.decide(ops, cid, "approve")
    _assert_guide_is_actionable(env, cid)
    pay = payment.prepare(ops, cid)
    for step in (payment.verify, payment.authorise, payment.issue):
        assert _guide_roles(cid) == ["finance"]
        _assert_guide_is_actionable(env, cid)
        pay = step(fin, cid, pay["id"])
    assert guide.steps_for(store.get_claim(cid))[0]["href"] == "/reconciliation"
    payment.reconcile(fin, cid, pay["id"])
    assert _guide_roles(cid) == ["claims_ops"]                                  # close
    _assert_guide_is_actionable(env, cid)
    from src.services import closure
    closure.close(ops, cid)
    assert _guide_roles(cid) == ["customer"] and "Done" in guide.steps_for(store.get_claim(cid))[0]["what"]


def test_guide_focus_is_the_claim_on_screen_or_the_latest_open_one(env):
    from src.api import guide
    assert guide.guide("customer")["claim"] is None
    cid = _registered(env)
    g = guide.guide("claims_ops")
    assert g["claim"]["id"] == cid and g["steps"][0]["mine"] is False and g["steps"][0]["role"] == "garage"
    assert guide.guide("claims_ops", "INT-NOPE")["claim"]["id"] == cid
