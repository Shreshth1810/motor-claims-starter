"""Claims API: read endpoints and every claim action. Each action is a service call that checks the actor's role
and the claim's status; status changes go through the workflow engine."""
from __future__ import annotations

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from src.api.deps import actor_for, role_can_open
from src.core import store
from src.core.workflow import get_workflow
from src.services import (
    adjudication, assessment, closure, customer, decisions, evidence, housekeeping, intake, payment, registration,
    review, shortcuts, triage,
)
from src.services.common import Forbidden, NotFound, abs_path, claim_for

router = APIRouter(prefix="/api", tags=["claims"])


# --- request bodies ------------------------------------------------------------------------------

class ChatIn(BaseModel):
    fnol_id: str | None = None
    turns: list[dict]
    files: list[str] = []


class ConfirmIn(BaseModel):
    fnol_id: str
    ai_result_ids: list[str]
    fields: dict
    garage_id: str


class RegisterIn(BaseModel):
    by: str = "vehicle_no"
    value: str | None = None


class DecisionIn(BaseModel):
    decision: str
    note: str | None = None
    corrected: dict | None = None


class TriageIn(BaseModel):
    claim_type: str
    routes: list[str]
    note: str | None = None


class FindingsIn(BaseModel):
    findings: list[dict]
    note: str | None = None


class LinesIn(BaseModel):
    lines: list[dict]


class InvoiceIn(BaseModel):
    lines: list[dict] | None = None
    invoice_no: str | None = None


class NoteIn(BaseModel):
    note: str | None = None


class DecideIn(BaseModel):
    outcome: str = "approve"
    note: str | None = None


# --- FNOL ----------------------------------------------------------------------------------------

@router.post("/fnol/upload")
async def fnol_upload(request: Request, file: UploadFile = File(...), fnol_id: str | None = Form(None)):
    return intake.upload_photo(actor_for(request), fnol_id, file.filename, await file.read(), file.content_type)


@router.post("/fnol/documents")
async def fnol_document(request: Request, file: UploadFile = File(...), doc_type: str = Form(...),
                        fnol_id: str | None = Form(None)):
    return intake.upload_document(actor_for(request), fnol_id, doc_type, file.filename, await file.read(),
                                  file.content_type)


@router.post("/fnol/chat")
def fnol_chat(body: ChatIn, request: Request):
    return intake.chat(actor_for(request), body.turns, body.fnol_id, body.files)


@router.post("/fnol/confirm")
def fnol_confirm(body: ConfirmIn, request: Request):
    return intake.confirm(actor_for(request), body.fnol_id, body.ai_result_ids, body.fields, body.garage_id)


# --- reading -------------------------------------------------------------------------------------

def _internal(request: Request):
    actor = actor_for(request)
    if not role_can_open(actor.role, "/claims"):
        raise Forbidden(f"Role {actor.role!r} may not view the internal claims list")
    return actor


@router.get("/claims")
def list_claims(request: Request, mine: bool = False):
    actor = _internal(request)
    from src.services.common import can_view
    statuses = get_workflow().statuses_owned_by(actor.role) if mine else None
    return [c for c in store.list_claims(statuses) if can_view(actor, c)]


@router.get("/claims/{claim_id}")
def get_claim(claim_id: str, request: Request):
    actor = _internal(request)
    claim = claim_for(actor, claim_id)
    return {
        "claim": claim,
        "events": store.list_events(claim_id),
        "ai_results": store.list_ai_results(claim_id),
        "checklist": evidence.checklist(claim),
        "allowed_actions": get_workflow().allowed_targets(claim["status"], actor.role),
    }


@router.get("/claims/{claim_id}/checklist")
def get_checklist(claim_id: str, request: Request):
    return evidence.checklist(claim_for(actor_for(request), claim_id))


@router.get("/claims/{claim_id}/documents/{doc_id}/file")
def get_document_file(claim_id: str, doc_id: str, request: Request):
    claim = claim_for(actor_for(request), claim_id)
    doc = next((d for d in claim.get("documents", []) if d["id"] == doc_id), None)
    if doc is None:
        raise NotFound("Document not found")
    return FileResponse(abs_path(doc["path"]), media_type=doc["mime_type"], filename=doc["filename"])


@router.get("/my/claims")
def my_claims(request: Request):
    return customer.my_claims(actor_for(request))


@router.get("/my/claims/{claim_id}")
def my_claim(claim_id: str, request: Request):
    return customer.tracker(actor_for(request), claim_id)


@router.get("/finance/payments")
def finance_payments(request: Request):
    actor = actor_for(request)
    if actor.role not in ("finance", "claims_ops"):
        raise Forbidden("Finance only")
    return payment.finance_queue()


# --- actions -------------------------------------------------------------------------------------

@router.get("/claims/{claim_id}/registration/preview")
def registration_preview(claim_id: str, request: Request, by: str = "vehicle_no", value: str | None = None):
    return registration.preview(claim_for(_internal(request), claim_id), by, value)


@router.post("/claims/{claim_id}/remove")
def remove_claim(claim_id: str, request: Request):
    """Demo housekeeping: take a practice claim off every list (claims operations only). Nothing is deleted."""
    return housekeeping.remove_claim(actor_for(request), claim_id)


@router.post("/claims/{claim_id}/register")
def register(claim_id: str, body: RegisterIn, request: Request):
    return registration.register(actor_for(request), claim_id, body.by, body.value)


@router.post("/claims/{claim_id}/documents")
async def upload_document(claim_id: str, request: Request, doc_type: str = Form(...), file: UploadFile = File(...)):
    return evidence.upload(actor_for(request), claim_id, doc_type, file.filename, await file.read(), file.content_type)


@router.post("/claims/{claim_id}/evidence/complete")
def evidence_complete(claim_id: str, request: Request):
    return evidence.complete(actor_for(request), claim_id)


# --- claims ops shortcuts: combined actions, AI steps run automatically ----------------------------

@router.post("/claims/{claim_id}/documents/accept-all")
def accept_all_documents(claim_id: str, request: Request):
    return shortcuts.accept_all_documents(actor_for(request), claim_id)


@router.post("/claims/{claim_id}/shortcut/register")
def shortcut_register(claim_id: str, request: Request):
    return shortcuts.accept_all_and_register(actor_for(request), claim_id)


@router.post("/claims/{claim_id}/shortcut/triage")
def shortcut_triage(claim_id: str, request: Request):
    return shortcuts.send_to_triage(actor_for(request), claim_id)


@router.post("/claims/{claim_id}/shortcut/route")
def shortcut_route(claim_id: str, request: Request):
    return shortcuts.accept_and_route(actor_for(request), claim_id)


@router.post("/claims/{claim_id}/shortcut/scope")
def shortcut_scope(claim_id: str, request: Request):
    return shortcuts.accept_findings_and_approve(actor_for(request), claim_id)


@router.post("/claims/{claim_id}/shortcut/adjudication")
def shortcut_adjudication(claim_id: str, request: Request):
    return shortcuts.match_and_send(actor_for(request), claim_id)


@router.post("/claims/{claim_id}/shortcut/approve")
def shortcut_approve(claim_id: str, request: Request):
    return shortcuts.accept_and_approve(actor_for(request), claim_id)


@router.post("/ai-results/{result_id}/decision")
def ai_decision(result_id: str, body: DecisionIn, request: Request):
    return decisions.decide(actor_for(request), result_id, body.decision, body.note, body.corrected)


@router.post("/claims/{claim_id}/triage/run")
def triage_run(claim_id: str, request: Request):
    return triage.run(actor_for(request), claim_id)


@router.post("/claims/{claim_id}/triage/confirm")
def triage_confirm(claim_id: str, body: TriageIn, request: Request):
    return triage.confirm(actor_for(request), claim_id, body.claim_type, body.routes, body.note)


@router.post("/claims/{claim_id}/review/analyse")
def review_analyse(claim_id: str, request: Request):
    return review.analyse(actor_for(request), claim_id)


@router.post("/claims/{claim_id}/review/findings")
def review_findings(claim_id: str, body: FindingsIn, request: Request):
    return review.submit_findings(actor_for(request), claim_id, body.findings, body.note)


@router.post("/claims/{claim_id}/estimate")
def estimate_submit(claim_id: str, body: LinesIn, request: Request):
    return assessment.submit_estimate(actor_for(request), claim_id, body.lines)


@router.get("/claims/{claim_id}/estimate/compare")
def estimate_compare(claim_id: str, request: Request):
    claim = claim_for(_internal(request), claim_id)
    return {"comparison": assessment.comparison(claim), "scope_preview": assessment.scope_preview(claim)}


@router.post("/claims/{claim_id}/scope/approve")
def scope_approve(claim_id: str, body: NoteIn, request: Request):
    return assessment.approve_scope(actor_for(request), claim_id, body.note)


@router.post("/claims/{claim_id}/repair/start")
def repair_start(claim_id: str, request: Request):
    return assessment.start_repair(actor_for(request), claim_id)


@router.post("/claims/{claim_id}/invoice")
def invoice_submit(claim_id: str, body: InvoiceIn, request: Request):
    return assessment.submit_invoice(actor_for(request), claim_id, body.lines, body.invoice_no)


@router.post("/claims/{claim_id}/invoice/match")
def invoice_match(claim_id: str, request: Request):
    return assessment.match_invoice(actor_for(request), claim_id)


@router.post("/claims/{claim_id}/adjudication/send")
def adjudication_send(claim_id: str, request: Request):
    return adjudication.send(actor_for(request), claim_id)


@router.post("/claims/{claim_id}/adjudication/summary")
def adjudication_summary(claim_id: str, request: Request):
    return adjudication.summary(actor_for(request), claim_id)


@router.post("/claims/{claim_id}/adjudication/decide")
def adjudication_decide(claim_id: str, body: DecideIn, request: Request):
    return adjudication.decide(actor_for(request), claim_id, body.outcome, body.note)


@router.post("/claims/{claim_id}/payments")
def payment_prepare(claim_id: str, request: Request):
    return payment.prepare(actor_for(request), claim_id)


_PAYMENT_ACTIONS = {"verify": payment.verify, "authorise": payment.authorise, "issue": payment.issue,
                    "reconcile": payment.reconcile}


@router.post("/claims/{claim_id}/payments/{payment_id}/{action}")
def payment_action(claim_id: str, payment_id: str, action: str, request: Request):
    fn = _PAYMENT_ACTIONS.get(action)
    if fn is None:
        raise NotFound(f"Unknown payment action {action!r}")
    return fn(actor_for(request), claim_id, payment_id)


@router.post("/claims/{claim_id}/close")
def close(claim_id: str, request: Request):
    return closure.close(actor_for(request), claim_id)


@router.get("/config/flow")
def flow():
    wf = get_workflow()
    return {"stages": wf.stages, "statuses": wf.statuses, "roles": wf.roles, "transitions": wf.transitions}
