"""Case 1 practice claims (data/samples/examples.yaml), each driven end to end through the API on the mock
provider: a different customer, car and accident, all on the Case 1 path (own damage up to Rs 50,000, low risk,
digital review, the handler's authority). The shares in the YAML are checked, so the sheet the user follows in
the app stays true.
"""
import pytest
import yaml
from fastapi.testclient import TestClient

from src.adapters import get_pas
from src.api.app import app
from src.core import timeutil
from src.core.config import ROOT
from src.core.seeding import load_all
from src.services.identity import split_name
from tests.cases.helpers import JPEG, Session, frozen_now, tiny_jpeg

EXAMPLES = yaml.safe_load((ROOT / "data" / "samples" / "examples.yaml").read_text(encoding="utf-8"))["examples"]


@pytest.fixture
def s(db, monkeypatch):
    frozen = frozen_now()
    monkeypatch.setattr(timeutil, "now", lambda: frozen)
    load_all()
    with TestClient(app) as client:
        yield Session(client)


def test_examples_are_distinct_customers_at_speedline():
    assert len({e["user_id"] for e in EXAMPLES}) == len(EXAMPLES) >= 5
    assert len({e["vehicle_no"] for e in EXAMPLES}) == len(EXAMPLES)


@pytest.mark.parametrize("ex", EXAMPLES, ids=[e["id"] for e in EXAMPLES])
def test_example_runs_the_case1_path(s, ex):
    user = ex["user_id"]
    # Sign in with name and mobile; the policy (and car) is picked from PAS. The mock AI answers for this car.
    policy = get_pas().find_policy(vehicle_no=ex["vehicle_no"])
    first, last = split_name(ex["customer"])
    signed = s.post("/api/session/customer", {"first_name": first.upper(), "last_name": last, "mobile": policy["mobile"]})
    assert signed["user"]["id"] == user and signed["policy"]["vehicle_no"] == ex["vehicle_no"]
    up = s.upload("/api/fnol/upload", "damage.jpg", tiny_jpeg(), JPEG)
    turns = [{"speaker": "customer", "text": ex["message"]}]
    r1 = s.post("/api/fnol/chat", {"fnol_id": up["fnol_id"], "turns": turns, "files": [up["file"]]})
    turns += [{"speaker": "assistant", "text": r1["result"]["output"]["reply"]},
              {"speaker": "customer", "text": ex["follow_up"]}]
    r2 = s.post("/api/fnol/chat", {"fnol_id": up["fnol_id"], "turns": turns})
    out = r2["result"]["output"]
    assert out["complete"] is True and out["extracted"]["vehicle_no"] == ex["vehicle_no"]
    assert out["extracted"]["driver_name"] == ex["customer"]
    s.fnol_documents(up["fnol_id"])
    claim = s.post("/api/fnol/confirm", {"fnol_id": up["fnol_id"], "ai_result_ids": [r1["result"]["id"], r2["result"]["id"]],
                                         "fields": out["extracted"], "garage_id": "G-01"})
    cid = claim["id"]
    assert claim["status"] == "registered" and claim["reporter"]["verified"] is True
    assert claim["vehicle"]["reg_no"] == ex["vehicle_no"]

    assert all(d["verdict"] == "pass" for d in claim["documents"])

    # Claims ops does not accept the RC: the guide sends this customer (not the default one) to upload a new
    # one, which ops then accepts, and only then registers the claim.
    s.as_role("claims_ops")
    rc = next(d for d in claim["documents"] if d["doc_type"] == "rc")
    s.post(f"/api/ai-results/{rc['ai_result_id']}/decision",
           {"decision": "overridden", "corrected": {"verdict": "fail"}, "note": "Photo of the RC is cut off"})
    s.verify_documents(cid)
    assert s.c.post(f"/api/claims/{cid}/register", json={"by": "vehicle_no"}).status_code == 409
    page = s.c.get(f"/claims/{cid}").text
    assert f'data-user="{user}"' in page and "Upload a new Registration certificate" in page
    s.as_role("customer", user)
    assert [c["id"] for c in s.get("/api/my/claims")] == [cid]
    assert s.upload(f"/api/claims/{cid}/documents", "rc2.jpg", tiny_jpeg(), JPEG, doc_type="rc")["verdict"] == "pass"
    s.as_role("claims_ops")
    s.verify_documents(cid)
    assert s.post(f"/api/claims/{cid}/register", {"by": "vehicle_no"})["status"] == "evidence_pending"

    # The garage's estimate.
    s.as_role("garage")
    est = s.post(f"/api/claims/{cid}/estimate", {"lines": ex["estimate"]})
    assert est["totals"]["total"] == ex["expected"]["estimate_total"]
    assert est["totals"]["total"] <= 50000

    s.as_role("claims_ops")
    assert s.post(f"/api/claims/{cid}/evidence/complete")["status"] == "under_triage"

    # Triage: low risk, digital review.
    tri = s.post(f"/api/claims/{cid}/triage/run")
    assert tri["risk"]["band"] == "low" and tri["risk"]["contributions"] == [], tri["risk"]
    assert tri["route"]["routes"] == ["digital"]
    s.post(f"/api/ai-results/{tri['ai_result_id']}/decision", {"decision": "accepted"})
    s.post(f"/api/claims/{cid}/triage/confirm", {"claim_type": "od", "routes": ["digital"]})

    # Digital review: every AI part maps onto the catalogue and the estimate matches the findings.
    route = s.post(f"/api/claims/{cid}/review/analyse")
    suggested = route["suggested_findings"]
    assert suggested and all(f["part_id"] for f in suggested)
    claim = s.post(f"/api/claims/{cid}/review/findings",
                   {"findings": [{"part_id": f["part_id"], "action": f["action"], "severity": f["severity"]} for f in suggested]})
    assert claim["status"] == "in_assessment"
    cmp_ = s.get(f"/api/claims/{cid}/estimate/compare")
    assert all(row["ok"] for row in cmp_["comparison"]), cmp_["comparison"]
    preview = cmp_["scope_preview"]
    assert (preview["insurer_share"], preview["customer_share"]) == (
        ex["expected"]["insurer_share"], ex["expected"]["customer_share"]), preview

    # Gate 1, repair, invoice, Gate 2 within the handler's limit, payment, closure.
    s.post(f"/api/claims/{cid}/scope/approve", {})
    s.as_role("garage")
    s.post(f"/api/claims/{cid}/repair/start")
    for doc_type, name in [("invoice", "invoice.jpg"), ("job_card", "jobcard.jpg"), ("completion_photos", "done.jpg")]:
        s.upload(f"/api/claims/{cid}/documents", name, tiny_jpeg((30, 120, 30)), JPEG, doc_type=doc_type)
    s.post(f"/api/claims/{cid}/invoice", {})
    s.as_role("claims_ops")
    assert s.post(f"/api/claims/{cid}/invoice/match")["status"] == "assessed"
    s.post(f"/api/claims/{cid}/adjudication/send")
    summary = s.post(f"/api/claims/{cid}/adjudication/summary")
    s.post(f"/api/ai-results/{summary['id']}/decision", {"decision": "accepted"})
    claim = s.post(f"/api/claims/{cid}/adjudication/decide", {"outcome": "approve"})
    assert claim["decision"]["authority_level"] == "handler"
    pay = s.post(f"/api/claims/{cid}/payments")
    assert pay["amount"] == ex["expected"]["insurer_share"]
    s.as_role("finance")
    for action in ("verify", "authorise", "issue"):
        pay = s.post(f"/api/claims/{cid}/payments/{pay['id']}/{action}")
    assert s.post(f"/api/claims/{cid}/payments/{pay['id']}/reconcile")["status"] == "settled"
    s.as_role("claims_ops")
    assert s.post(f"/api/claims/{cid}/close")["status"] == "closed"
    policy_no = claim["policy"]["policy_no"]
    assert get_pas().find_policy(policy_no=policy_no)["renewal_ncb_pct"] == 0
    s.screens_render(cid, "claims_ops", customer_user=user)
    # The customer's own pages show the practice hint and their claim; the garage sees the claim.
    s.as_role("customer", user)
    assert ex["customer"] in s.c.get("/my-claims").text
