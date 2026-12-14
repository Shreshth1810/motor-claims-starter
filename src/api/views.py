"""Builds what the screens show: the claim workspace, the action bar for the current role and status, and the
garage and finance lists. Presentation only; every action posts to a service through the API."""
from __future__ import annotations

import json

from src.core import store
from src.core.config import flow_config, rules_config
from src.core.workflow import get_workflow
from src.services import assessment, evidence
from src.services.common import Actor, can_view
from src.services.evidence import current_estimate

LIVE_PAYMENTS = ("prepared", "verified", "authorised", "issued", "pending", "settled")


def _action(label: str, api: str, body: dict | None = None, *, enabled: bool = True, hint: str | None = None,
            prompt: str | None = None, kind: str = "primary", tab: str | None = None) -> dict:
    return {"label": label, "api": api, "body": json.dumps(body or {}), "enabled": enabled, "hint": hint,
            "prompt": prompt, "kind": kind, "tab": tab}


def actions(claim: dict, actor: Actor) -> list[dict]:
    """The actions this role may take on this claim now (only those the services would allow)."""
    st, role, cid = claim["status"], actor.role, claim["id"]
    base = f"/api/claims/{cid}"
    out: list[dict] = []
    if role == "claims_ops":
        if st == "registered":
            ready, gaps = evidence.customer_documents_ready(claim)
            out.append(_action("Register claim (PAS lookup, CMS number)", f"{base}/register", {"by": "vehicle_no"},
                               enabled=ready, hint=None if ready else "Verify the documents first: " + "; ".join(gaps)))
        elif st == "evidence_pending":
            ready, gaps = evidence.evidence_ready(claim)
            out.append(_action("Send to triage", f"{base}/evidence/complete", enabled=ready,
                               hint=None if ready else "Waiting for: " + "; ".join(gaps)))
        elif st == "under_triage":
            tri = claim.get("triage")
            if not tri:
                out.append(_action("Run triage (rules + AI explanation)", f"{base}/triage/run"))
            else:
                ai = store.get_ai_result(tri["ai_result_id"])
                routes = tri["route"]["routes"]
                out.append(_action(f"Confirm OD and route: {', '.join(routes)}", f"{base}/triage/confirm",
                                   {"claim_type": claim["claim_type"], "routes": routes},
                                   enabled=bool(ai and ai["decision"]),
                                   hint=None if ai and ai["decision"] else "Accept or override the risk explanation first"))
        elif st == "in_review":
            route = next((r for r in claim["review"]["routes"] if r["route"] == "digital"), None)
            if route and not route.get("ai_result_id"):
                out.append(_action("Analyse damage (AI)", f"{base}/review/analyse"))
            elif route:
                out.append(_action("Review the parts list in the Survey tab", "", tab="Survey", kind="link"))
        elif st == "in_assessment":
            est = current_estimate(claim)
            issues = [r for r in assessment.comparison(claim) if not r["ok"]]
            out.append(_action("Approve repair scope (Gate 1)", f"{base}/scope/approve", enabled=bool(est),
                               hint=None if est else "Waiting for the garage estimate",
                               prompt="Estimate lines differ from the findings. Note why you approve anyway:" if issues else None))
        elif st == "repair_in_progress":
            invoice = (claim.get("repair") or {}).get("invoice")
            out.append(_action("Match invoice to approved scope", f"{base}/invoice/match", enabled=bool(invoice),
                               hint=None if invoice else "Waiting for the garage's invoice"))
        elif st == "assessed":
            out.append(_action("Send to adjudication", f"{base}/adjudication/send"))
        elif st == "in_adjudication":
            adj = claim.get("adjudication") or {}
            if not adj.get("ai_result_id"):
                out.append(_action("Get AI admissibility summary", f"{base}/adjudication/summary"))
            else:
                ai = store.get_ai_result(adj["ai_result_id"])
                amount = claim["assessment"]["assessed_net"]
                limit = actor.user.get("authority_limit")
                out.append(_action(f"Approve {amount:,.2f} (Gate 2)", f"{base}/adjudication/decide",
                                   {"outcome": "approve"}, enabled=bool(ai and ai["decision"]),
                                   hint=None if ai and ai["decision"] else "Accept or override the AI summary first"))
                if limit is not None and amount > limit:
                    out[-1]["hint"] = f"Above your limit of {limit:,}: escalation is built in Case 9"
        elif st == "payment_in_progress":
            if not any(p["status"] in LIVE_PAYMENTS for p in claim.get("payments", [])):
                out.append(_action("Prepare payment to garage", f"{base}/payments"))
        elif st == "settled":
            out.append(_action("Send settlement notice and close", f"{base}/close"))
    elif role == "garage":
        if st in assessment.ESTIMATE_STATUSES and not claim.get("scope"):
            label = "Revise estimate" if current_estimate(claim) else "Submit estimate"
            out.append(_action(f"{label} in the Assessment & repair tab", "", tab="Assessment & repair", kind="link"))
        elif st == "scope_approved":
            out.append(_action("Start repair", f"{base}/repair/start"))
        elif st == "repair_in_progress":
            have = {d["doc_type"] for d in claim.get("documents", [])}
            needed = [d for d in rules_config()["uploads"]["invoice_documents_required"] if d not in have]
            out.append(_action("Submit final invoice (as approved scope)", f"{base}/invoice",
                               enabled=not (claim.get("repair") or {}).get("invoice")))
            if needed:
                out.append(_action("Upload " + ", ".join(n.replace("_", " ") for n in needed) + " in the tab", "",
                                   tab="Assessment & repair", kind="link"))
    elif role == "finance" and st == "payment_in_progress":
        for p in claim.get("payments", []):
            out.extend(payment_actions(cid, p))
    return out


def payment_actions(claim_id: str, p: dict) -> list[dict]:
    base = f"/api/claims/{claim_id}/payments/{p['id']}"
    step = {"prepared": ("Verify", "verify"), "verified": ("Authorise", "authorise"),
            "authorised": ("Issue via bank", "issue")}.get(p["status"])
    if step:
        return [_action(f"{step[0]} {p['id']}", f"{base}/{step[1]}")]
    if p["status"] == "settled" and not p.get("reconciled"):
        return [_action(f"Reconcile {p['id']}", f"{base}/reconcile")]
    return []


def current_ai(claim: dict, results: list[dict]) -> dict | None:
    """The AI output for the current stage: the first undecided one for it, else the latest for it."""
    stage_task = {"evidence_pending": "check_document", "under_triage": "score_risk", "in_review": "analyse_damage",
                  "in_adjudication": "summarise_admissibility", "intimated": "intake_chat",
                  "registered": "intake_chat"}.get(claim["status"])
    pool = [r for r in results if r["task"] == stage_task] if stage_task else []
    if not pool:
        return results[-1] if results else None
    undecided = [r for r in pool if r["decision"] is None]
    return undecided[0] if undecided else pool[-1]


def workspace(claim: dict, actor: Actor) -> dict:
    results = store.list_ai_results(claim["id"])
    decidable = flow_config()["ai_decision_roles"]
    for r in results:
        r["can_decide"] = (r["decision"] is None and actor.role in decidable.get(r["task"], [])
                           and r["task"] not in ("analyse_damage", "intake_chat"))
    by_id = {r["id"]: r for r in results}
    est = current_estimate(claim)
    route = next((r for r in (claim.get("review") or {}).get("routes", []) if r["route"] == "digital"), None)
    catalogue = store.list_rows("parts_catalogue")
    return {
        "checklist": evidence.checklist(claim),
        "documents": claim.get("documents", []),
        "ai_results": results,
        "ai_by_id": by_id,
        "current_ai": current_ai(claim, results),
        "triage": claim.get("triage"),
        "route": route,
        "estimate": est,
        "comparison": assessment.comparison(claim) if est else [],
        "scope_preview": assessment.scope_preview(claim) if est and not claim.get("scope") else None,
        "catalogue": catalogue,
        "gst_rate": rules_config()["assessment"]["gst_rate"],
        "catalogue_json": json.dumps([{"id": p["id"], "name": p["name"], "material": p["material"],
                                       "price": p["price_by_segment"][claim["vehicle"]["body_type"]]}
                                      for p in catalogue]),
        "can_edit_findings": actor.role == "claims_ops" and claim["status"] == "in_review" and route
                             and route.get("ai_result_id") and route["status"] == "open",
        "can_estimate": actor.role == "garage" and claim["status"] in assessment.ESTIMATE_STATUSES
                        and not claim.get("scope"),
        "can_upload_invoice_docs": actor.role == "garage" and claim["status"] == "repair_in_progress",
        "invoice_doc_types": {k: v for k, v in rules_config()["document_uploads"].items() if "garage" in v["roles"]},
        "actions": actions(claim, actor),
        "payments": claim.get("payments", []),
        "events": store.list_events(claim["id"]),
    }


def garage_jobs(actor: Actor) -> list[dict]:
    wf = get_workflow()
    rows = []
    before_garage = set(get_workflow().flow.get("garage_jobs_exclude_statuses", []))
    for c in store.list_claims():
        if not can_view(actor, c) or "garage" not in c or c["status"] in before_garage:
            continue
        todo = [a["label"] for a in actions(c, actor)]
        rows.append({**c, "status_label": wf.label(c["status"]), "todo": todo})
    return rows
