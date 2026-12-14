"""Case 1, the happy path, end to end through the API on the mock provider.

Rohan Mehta signs in with his name and mobile (the policy is picked from PAS) and reports a small accident in
the app chat, uploading RC, DL, a photo and a video with the report; the system verifies him against PAS; claims
ops accepts every document check and registers the claim; Speedline Motors then submits its estimate; triage
scores low risk and routes to digital review; ops accepts the damage findings and
approves the repair scope (Gate 1); the garage repairs and invoices; ops matches the invoice; the handler
approves within his limit (Gate 2); finance verifies, authorises, issues and reconciles; ops closes the claim.
"""
import re

import pytest
from fastapi.testclient import TestClient

from src.adapters import get_cms, get_pas
from src.api.app import app
from src.core import store, timeutil
from src.core.seeding import load_all
from tests.cases.helpers import JPEG, Session, frozen_now, tiny_jpeg

# The estimate Speedline Motors submits: parts priced from the catalogue for a hatchback, labour at Rs 1,100/h.
ESTIMATE = [
    {"kind": "part", "part_id": "P-001", "qty": 1},                   # front bumper, plastic, 6,500
    {"kind": "part", "part_id": "P-003", "qty": 1},                   # grille, plastic, 2,200
    {"kind": "paint_material", "part_id": "P-059", "qty": 2},         # paint material, 2 panels, 7,000
    {"kind": "labour", "description": "Bonnet denting", "hours": 3},  # 3,300
    {"kind": "labour", "description": "Bumper remove and refit", "hours": 2},   # 2,200
    {"kind": "labour", "description": "Paint labour, 2 panels", "hours": 4},    # 4,400
]
# Gross 25,600 + 18% GST 4,608 = 30,208. Depreciation 50% on plastic and paint material = 7,850.
# Net 17,750 + GST 3,195 = 20,945, minus the Rs 1,000 deductible (1,197 cc) = 19,945 insurer share.
INSURER_SHARE = 19945.0
CUSTOMER_SHARE = 10263.0

EXPECTED_STATUSES = [
    "intimated", "registered", "evidence_pending", "under_triage", "in_review", "in_assessment",
    "scope_approved", "repair_in_progress", "assessed", "in_adjudication", "payment_in_progress", "settled",
    "closed",
]


@pytest.fixture
def s(db, monkeypatch):
    frozen = frozen_now()
    monkeypatch.setattr(timeutil, "now", lambda: frozen)
    load_all()
    with TestClient(app) as client:
        yield Session(client)


def test_case_01_happy_path(s):
    # 1. FNOL: the customer signs in with name and mobile, chats, attaches a photo, uploads the documents and
    #    confirms the summary.
    signed = s.post("/api/session/customer", {"first_name": "rohan", "last_name": " Mehta ", "mobile": "+91 98765 01001"})
    assert signed["user"]["id"] == "U-CUST" and signed["policy"]["vehicle_no"] == "MH 02 DN 4521"
    up = s.upload("/api/fnol/upload", "front.jpg", tiny_jpeg(), JPEG)
    fnol_id = up["fnol_id"]
    turns = [{"speaker": "customer", "text": "I hit a road divider on the Western Express Highway, about two hours ago."}]
    r1 = s.post("/api/fnol/chat", {"fnol_id": fnol_id, "turns": turns, "files": [up["file"]]})
    assert r1["result"]["output"]["complete"] is False
    turns += [{"speaker": "assistant", "text": r1["result"]["output"]["reply"]},
              {"speaker": "customer", "text": "Nobody is hurt and no other vehicle was involved."}]
    r2 = s.post("/api/fnol/chat", {"fnol_id": fnol_id, "turns": turns})
    out = r2["result"]["output"]
    assert out["complete"] is True and out["suggested_claim_type"] == "od"
    confirm = {"fnol_id": fnol_id, "ai_result_ids": [r1["result"]["id"], r2["result"]["id"]],
               "fields": out["extracted"], "garage_id": "G-01"}
    r = s.c.post("/api/fnol/confirm", json=confirm)
    assert r.status_code == 400 and "Registration certificate" in r.text      # documents come with the report
    s.fnol_documents(fnol_id)
    claim = s.post("/api/fnol/confirm", {"fnol_id": fnol_id, "ai_result_ids": [r1["result"]["id"], r2["result"]["id"]],
                                         "fields": out["extracted"], "garage_id": "G-01"})
    cid = claim["id"]
    # 2. Automatic verification: the reporter's mobile matches PAS, so the system registered the claim.
    assert claim["status"] == "registered"
    assert claim["reporter"]["verified"] is True
    assert claim["flags"]["late_intimation"] is False
    assert claim["channel"] == "app"
    assert sorted(d["doc_type"] for d in claim["documents"]) == ["damage_photos", "damage_photos", "dl", "rc"]
    assert all(d["verdict"] == "pass" and d["decision"] is None for d in claim["documents"])
    s.screens_render(cid, "claims_ops")
    s.as_role("garage")
    assert f'href="/claims/{cid}"' not in s.c.get("/jobs").text     # the garage comes in after registration

    # 3. Claims ops verifies the documents, then registers the claim.
    s.as_role("claims_ops")
    detail = s.get(f"/api/claims/{cid}")
    assert {i["id"]: i["status"] for i in detail["checklist"]}["rc"] == "awaiting review"
    assert s.c.post(f"/api/claims/{cid}/register", json={"by": "vehicle_no"}).status_code == 409
    s.verify_documents(cid)
    dl = next(d for d in s.get(f"/api/claims/{cid}")["claim"]["documents"] if d["doc_type"] == "dl")
    assert dl["rule_checks"][0] == {**dl["rule_checks"][0], "rule": "dl_valid_on_loss_date", "passed": True}
    preview = s.get(f"/api/claims/{cid}/registration/preview?by=mobile&value=9876501001")
    assert preview["in_force"] is True and preview["duplicates"] == []
    claim = s.post(f"/api/claims/{cid}/register", {"by": "vehicle_no"})
    assert claim["status"] == "evidence_pending"
    assert re.fullmatch(r"MC-\d{4}-\d{6}", claim["claim_no"])
    s.screens_render(cid, "claims_ops")
    assert claim["sla"]["started_at"]

    # 4. Evidence: the documents are verified; the garage now submits its estimate.
    s.as_role("customer")
    tracker = s.get(f"/api/my/claims/{cid}")
    assert tracker["can_upload"] is True                          # a replacement could still be sent
    s.as_role("garage")
    assert f'href="/claims/{cid}"' in s.c.get("/jobs").text
    est = s.post(f"/api/claims/{cid}/estimate", {"lines": ESTIMATE})
    assert est["totals"] == {"subtotal": 25600.0, "gst": 4608.0, "total": 30208.0}
    s.screens_render(cid, "claims_ops")

    s.as_role("claims_ops")
    checklist = s.get(f"/api/claims/{cid}/checklist")
    assert all(i["status"] == "pass" for i in checklist)
    assert s.post(f"/api/claims/{cid}/evidence/complete")["status"] == "under_triage"
    s.screens_render(cid, "claims_ops")

    # 5. Triage: low risk, no signals, digital review.
    tri = s.post(f"/api/claims/{cid}/triage/run")
    assert tri["risk"]["score"] == 0 and tri["risk"]["band"] == "low"
    assert tri["risk"]["contributions"] == [] and tri["risk"]["hard_stops"] == []
    assert tri["route"]["routes"] == ["digital"]
    assert tri["cover"]["in_force"] is True
    s.screens_render(cid, "claims_ops")
    r = s.c.post(f"/api/claims/{cid}/triage/confirm", json={"claim_type": "od", "routes": ["digital"]})
    assert r.status_code == 409                                       # AI explanation not yet accepted
    s.post(f"/api/ai-results/{tri['ai_result_id']}/decision", {"decision": "accepted"})
    claim = s.post(f"/api/claims/{cid}/triage/confirm", {"claim_type": "od", "routes": ["digital"]})
    assert claim["status"] == "in_review" and claim["risk_band"] == "low"
    s.screens_render(cid, "claims_ops")

    # 6. Digital review: damage vision, ops accepts the parts list.
    route = s.post(f"/api/claims/{cid}/review/analyse")
    suggested = route["suggested_findings"]
    assert [f["part_id"] for f in suggested] == ["P-001", "P-003", "P-004"]
    s.screens_render(cid, "claims_ops")
    claim = s.post(f"/api/claims/{cid}/review/findings",
                   {"findings": [{"part_id": f["part_id"], "action": f["action"], "severity": f["severity"]} for f in suggested]})
    assert claim["status"] == "in_assessment"

    # 7. Assessment: estimate matches the findings; Gate 1; repair; invoice; match.
    cmp_ = s.get(f"/api/claims/{cid}/estimate/compare")
    assert all(row["ok"] for row in cmp_["comparison"])
    s.screens_render(cid, "claims_ops")
    assert cmp_["scope_preview"]["insurer_share"] == INSURER_SHARE
    claim = s.post(f"/api/claims/{cid}/scope/approve", {})
    assert claim["status"] == "scope_approved"
    s.screens_render(cid, "claims_ops")
    assert (claim["scope"]["insurer_share"], claim["scope"]["customer_share"]) == (INSURER_SHARE, CUSTOMER_SHARE)
    s.as_role("garage")
    assert s.post(f"/api/claims/{cid}/repair/start")["status"] == "repair_in_progress"
    for doc_type, name in [("invoice", "invoice.jpg"), ("job_card", "jobcard.jpg"), ("completion_photos", "done.jpg")]:
        s.upload(f"/api/claims/{cid}/documents", name, tiny_jpeg((30, 120, 30)), JPEG, doc_type=doc_type)
    inv = s.post(f"/api/claims/{cid}/invoice", {})
    assert inv["totals"]["total"] == 30208.0
    s.screens_render(cid, "claims_ops")
    s.as_role("claims_ops")
    claim = s.post(f"/api/claims/{cid}/invoice/match")
    assert claim["status"] == "assessed"
    assert claim["assessment"]["assessed_net"] == INSURER_SHARE
    s.screens_render(cid, "claims_ops")

    # 8. Adjudication: AI summary accepted, the handler approves within his Rs 50,000 limit (Gate 2).
    assert s.post(f"/api/claims/{cid}/adjudication/send")["status"] == "in_adjudication"
    summary = s.post(f"/api/claims/{cid}/adjudication/summary")
    assert summary["output"]["recommendation"] == "admissible"
    s.screens_render(cid, "claims_ops")
    s.post(f"/api/ai-results/{summary['id']}/decision", {"decision": "accepted"})
    claim = s.post(f"/api/claims/{cid}/adjudication/decide", {"outcome": "approve"})
    assert claim["status"] == "payment_in_progress"
    assert claim["decision"]["handler"] == "Rahul Verma" and claim["decision"]["authority_level"] == "handler"

    # 9. Payment: ops prepares; finance verifies, authorises, issues and reconciles.
    pay = s.post(f"/api/claims/{cid}/payments")
    assert pay["amount"] == INSURER_SHARE and pay["payee_id"] == "G-01"
    s.screens_render(cid, "finance")
    s.as_role("finance")
    queue = s.get("/api/finance/payments")
    assert [p["id"] for p in queue] == [pay["id"]]
    for action, status in [("verify", "verified"), ("authorise", "authorised"), ("issue", "settled")]:
        pay = s.post(f"/api/claims/{cid}/payments/{pay['id']}/{action}")
        assert pay["status"] == status
    assert pay["txn_ref"].startswith("MBK")
    claim = s.post(f"/api/claims/{cid}/payments/{pay['id']}/reconcile")
    assert claim["status"] == "settled"
    s.screens_render(cid, "claims_ops")

    # 10. Closure: notice sent, CMS closed, NCB reset, claim closed.
    s.as_role("claims_ops")
    claim = s.post(f"/api/claims/{cid}/close")
    assert claim["status"] == "closed"
    assert get_cms().get_claim(claim["claim_no"])["status"] == "closed"
    assert get_pas().find_policy(policy_no="PCP-2611001")["renewal_ncb_pct"] == 0
    s.screens_render(cid, "customer")
    s.as_role("customer")
    tracker = s.get(f"/api/my/claims/{cid}")
    assert tracker["status"] == "closed"
    assert pay["txn_ref"] in tracker["messages"][0]["body"]
    assert [c["id"] for c in s.get("/api/my/claims")] == [cid]

    # Audit: every status move is an event, in the expected order, made through the workflow engine.
    events = store.list_events(cid)
    moves = [e["to_status"] for e in events if e["kind"] in ("created", "status_change")]
    assert moves == EXPECTED_STATUSES
    actors = {e["to_status"]: e["actor_role"] for e in events if e["kind"] == "status_change"}
    assert actors["registered"] == "system" and actors["settled"] == "system"
    assert actors["repair_in_progress"] == "garage" and actors["payment_in_progress"] == "claims_ops"

    # AI recommends, humans decide: all five tasks ran on this claim and each result has a human decision.
    ai = store.list_ai_results(cid)
    assert {r["task"] for r in ai} == {"intake_chat", "check_document", "analyse_damage", "score_risk",
                                       "summarise_admissibility"}
    final_chat = [r for r in ai if r["task"] == "intake_chat"][-1]
    assert final_chat["decision"] == "accepted" and final_chat["decided_by"] == "Rohan Mehta"
    assert all(r["decision"] for r in ai if r["task"] != "intake_chat")
