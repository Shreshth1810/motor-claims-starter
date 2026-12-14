"""The "Next step" guide: for a claim, who acts next, what they do and where to find it.

Presentation only. It reads the same claim state the action buttons and services use, so it never points at a
step the services would refuse. Steps that can happen in parallel (evidence: customer uploads, garage estimate,
ops checks) are all listed.
"""
from __future__ import annotations

from urllib.parse import quote

from src.core import store
from src.core.config import rules_config
from src.core.workflow import get_workflow
from src.services import evidence
from src.services.evidence import current_estimate

from src.api.views import LIVE_PAYMENTS

GARAGE_TAB = "Assessment & repair"


def _person(role: str) -> str:
    cfg = get_workflow().roles[role]
    user = store.get_row("users", cfg["demo_user"]) or {}
    return user.get("name", cfg["label"])


def _step(role: str, what: str, where: str, href: str) -> dict:
    return {"role": role, "role_label": get_workflow().roles[role]["label"], "person": _person(role),
            "what": what, "where": where, "href": href}


def _claim_href(cid: str, tab: str | None = None) -> str:
    return f"/claims/{cid}" + (f"?tab={quote(tab)}" if tab else "")


def steps_for(claim: dict | None) -> list[dict]:
    """The next step(s) for this claim; with no claim, reporting one."""
    if claim is None:
        return [_step("customer", "Report a claim by chatting with the assistant, then confirm the summary.",
                      "Report a claim", "/report")]
    cid, st = claim["id"], claim["status"]
    ops = lambda what, where, tab=None: _step("claims_ops", what, where, _claim_href(cid, tab))  # noqa: E731
    garage = lambda what, where: _step("garage", what, where, _claim_href(cid, GARAGE_TAB))  # noqa: E731
    tracker = f"/tracker?claim={cid}"

    if st == "intimated":
        return [_step("customer_service", "Verify the reporter: their mobile did not match the policy record.",
                      "Claim page", _claim_href(cid))]
    if st == "registered":
        return [ops("Register the claim: look the policy up and get a claim number.",
                    "Claim page, bottom bar: Register claim")]
    if st == "evidence_pending":
        out = []
        items = evidence.checklist(claim)
        to_upload = [i["label"] for i in items if i["source"] == "upload" and i["uploader"] == "customer"
                     and i["required_by"] == "evidence" and i["status"] in ("missing", "fail")]
        if to_upload:
            out.append(_step("customer", "Upload " + ", ".join(to_upload) + ".",
                             "Claim tracker, Documents: pick the type, choose the file, Upload", tracker))
        if not current_estimate(claim):
            out.append(garage("Build and submit the repair estimate.",
                              "Jobs, open the claim, Assessment & repair tab: add lines, Submit estimate"))
        waiting = [i["label"] for i in items if i["status"] == "awaiting review"]
        if waiting:
            out.append(ops("Check the AI document checks and accept or override each one.",
                           "Claim page, Documents tab: Accept or Override on each file", "Documents"))
        if not out:
            out.append(ops("All documents are in: send the claim to triage.",
                           "Claim page, bottom bar: Send to triage", "Documents"))
        return out
    if st == "under_triage":
        tri = claim.get("triage")
        if not tri:
            return [ops("Run triage: the rules score the risk and pick the route; AI explains.",
                        "Claim page, bottom bar: Run triage", "Summary")]
        ai = store.get_ai_result(tri["ai_result_id"])
        if not (ai and ai["decision"]):
            return [ops("Read the AI's risk explanation and accept or override it.",
                        "Claim page, AI assist panel on the right: Accept", "Summary")]
        return [ops("Confirm the claim type and route.", "Claim page, bottom bar: Confirm OD and route", "Summary")]
    if st == "in_review":
        route = next((r for r in claim["review"]["routes"] if r["route"] == "digital"), {})
        if not route.get("ai_result_id"):
            return [ops("Run the AI damage analysis on the photos and video.",
                        "Claim page, bottom bar: Analyse damage", "Survey")]
        return [ops("Check the AI's damaged-parts list, correct it if needed, and accept it.",
                    "Claim page, Survey tab: Accept findings and complete review", "Survey")]
    if st == "in_assessment":
        if not current_estimate(claim):
            return [garage("Submit the repair estimate.", "Jobs, open the claim, Assessment & repair tab")]
        return [ops("Compare the estimate with the findings and approve the repair scope (Gate 1).",
                    "Claim page, Assessment & repair tab, then bottom bar: Approve repair scope", GARAGE_TAB)]
    if st == "scope_approved":
        return [garage("Start the repair.", "Jobs, open the claim, bottom bar: Start repair")]
    if st == "repair_in_progress":
        repair = claim.get("repair") or {}
        have = {d["doc_type"] for d in claim.get("documents", [])}
        labels = rules_config()["document_uploads"]
        needed = [labels[d]["label"] for d in rules_config()["uploads"]["invoice_documents_required"] if d not in have]
        if needed or not repair.get("invoice"):
            what = ("Upload " + ", ".join(needed) + ", then submit the final invoice.") if needed \
                else "Submit the final invoice."
            return [garage(what, "Jobs, open the claim, Assessment & repair tab, then bottom bar: Submit final invoice")]
        return [ops("Match the garage's invoice to the approved scope.",
                    "Claim page, bottom bar: Match invoice to approved scope", GARAGE_TAB)]
    if st == "assessed":
        return [ops("Send the claim to adjudication.", "Claim page, bottom bar: Send to adjudication", "Adjudication")]
    if st == "in_adjudication":
        adj = claim.get("adjudication") or {}
        if not adj.get("ai_result_id"):
            return [ops("Ask the AI for the admissibility summary.",
                        "Claim page, bottom bar: Get AI admissibility summary", "Adjudication")]
        ai = store.get_ai_result(adj["ai_result_id"])
        if not (ai and ai["decision"]):
            return [ops("Read the AI summary and accept or override it.",
                        "Claim page, AI assist panel on the right: Accept", "Adjudication")]
        return [ops("Approve the claim amount within your authority (Gate 2).",
                    "Claim page, bottom bar: Approve (Gate 2)", "Adjudication")]
    if st == "payment_in_progress":
        live = [p for p in claim.get("payments", []) if p["status"] in LIVE_PAYMENTS]
        if not live:
            return [ops("Prepare the payment to the garage.", "Claim page, bottom bar: Prepare payment", "Payments")]
        p = live[-1]
        nxt = {"prepared": ("Verify", "verify"), "verified": ("Authorise", "authorise"),
               "authorised": ("Issue via bank", "issue")}.get(p["status"])
        if nxt:
            return [_step("finance", f"{nxt[0]} payment {p['id']}.", f"Payment queue: {nxt[0]}", "/payments")]
        if p["status"] == "settled" and not p.get("reconciled"):
            return [_step("finance", f"Reconcile payment {p['id']} with the bank record.",
                          "Reconciliation: Reconcile", "/reconciliation")]
        return [_step("finance", f"Payment {p['id']} is {p['status']} at the bank.", "Reconciliation",
                      "/reconciliation")]
    if st == "settled":
        return [ops("Send the settlement notice and close the claim.",
                    "Claim page, bottom bar: Send settlement notice and close", "Payments")]
    if st == "closed":
        return [_step("customer", "Done. The claim is closed; see the settlement message in the tracker. "
                      "Run python scripts/seed.py to start a fresh run.", "Claim tracker", tracker)]
    return []


def focus_claim(claim_id: str | None) -> dict | None:
    """The claim the guide talks about: the one on screen, else the most recently updated open claim."""
    if claim_id and claim_id != "preview":
        claim = store.get_claim(claim_id)
        if claim and claim.get("vehicle"):
            return claim
    claims = [c for c in store.list_claims() if c.get("vehicle")]
    if not claims:
        return None
    open_ = [c for c in claims if c["status"] not in ("closed", "rejected")]
    return max(open_ or claims, key=lambda c: c["updated_at"])


def guide(current_role: str, claim_id: str | None = None) -> dict:
    claim = focus_claim(claim_id)
    steps = steps_for(claim)
    for s in steps:
        s["mine"] = s["role"] == current_role
    return {"claim": {"id": claim["id"], "ref": claim.get("claim_no") or claim["id"], "status": claim["status"],
                      "status_label": get_workflow().label(claim["status"])} if claim else None,
            "steps": steps}
