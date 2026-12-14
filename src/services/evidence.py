"""Evidence: uploads, the AI document check plus rule checks, the mandatory-document checklist and the move to
triage. The AI reads the document; the rules engine decides (e.g. DL valid on the loss date); a person accepts
or overrides each check."""
from __future__ import annotations

import mimetypes
from datetime import date, datetime

from src.ai import tasks
from src.ai.schemas import FileRef
from src.core import rules, store
from src.core.config import rules_config
from src.services.common import (
    Actor, Conflict, Forbidden, ServiceError, abs_path, claim_for, claim_folder, event, move, new_id, now_iso,
    rel_path, require_role, require_status, save_file,
)


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    value = value.strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def _computed_verdict(doc: dict) -> str:
    """AI verdict combined with rule checks: any failed rule fails the document."""
    if doc.get("ai_verdict") is None:
        return "pending"
    if doc["ai_verdict"] != "pass" or any(not c["passed"] for c in doc.get("rule_checks", [])):
        return "fail"
    return "pass"


def run_check(claim: dict, doc: dict) -> dict:
    """Run check_document on one document and apply rule checks. Mutates and returns doc."""
    result = tasks.check_document({
        "expected_doc_type": doc["doc_type"],
        "files": [FileRef(path=str(abs_path(doc["path"])), mime_type=doc["mime_type"], ref=doc["id"])],
        "policy_vehicle_no": claim["vehicle"]["reg_no"],
        "policy_holder_name": claim["policy"]["holder_name"],
        "loss_date": claim["loss"]["date"],
    }, claim_id=claim["id"])
    out = result["output"]
    fields = {f["name"]: f["value"] for f in out["extracted_fields"]}
    checks = []
    if doc["doc_type"] == "dl":
        valid_to, valid_from = _parse_date(fields.get("valid_to")), _parse_date(fields.get("valid_from"))
        ok = rules.dl_valid_on(date.fromisoformat(claim["loss"]["date"]), valid_to, valid_from)
        checks.append({"rule": "dl_valid_on_loss_date", "passed": ok,
                       "detail": f"Valid {fields.get('valid_from', '?')} to {fields.get('valid_to', '?')}; "
                                 f"loss on {claim['loss']['date']}"})
        claim["driver"].update(dl_no=fields.get("dl_no"), dl_valid_to=fields.get("valid_to"), dl_valid=ok)
    doc.update(ai_result_id=result["id"], ai_verdict=out["verdict"], ai_confidence=result["confidence"],
               extracted=fields, quality_issues=out["quality_issues"], rule_checks=checks,
               decision=None, decided_by=None)
    doc["verdict"] = _computed_verdict(doc)
    return doc


def add_document(*, claim_id: str, actor: Actor, doc_type: str, filename: str, data: bytes, mime: str | None,
                 source: str = "upload") -> dict:
    """Store a file on the claim and run the AI check if its type needs one. Returns the document record."""
    cfg = rules_config()["document_uploads"].get(doc_type)
    if cfg is None:
        raise ServiceError(f"Unknown document type: {doc_type}")
    mime = mime or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    path = save_file(claim_folder(claim_id), filename, data)
    claim = store.get_claim(claim_id)
    doc = {
        "id": new_id("DOC"), "doc_type": doc_type, "label": cfg["label"], "filename": filename,
        "path": rel_path(path), "mime_type": mime, "size": len(data), "source": source,
        "uploaded_by": {"role": actor.role, "name": actor.name}, "uploaded_at": now_iso(),
        "ai_check": bool(cfg.get("ai_check")), "verdict": "pending" if cfg.get("ai_check") else "received",
    }
    if doc["ai_check"]:
        run_check(claim, doc)
    claim.setdefault("documents", []).append(doc)
    store.save_claim(claim)
    event(claim_id, "document_uploaded", actor, {"document_id": doc["id"], "doc_type": doc_type,
                                                  "ai_verdict": doc.get("ai_verdict")})
    return doc


def upload(actor: Actor, claim_id: str, doc_type: str, filename: str, data: bytes, mime: str | None) -> dict:
    claim = claim_for(actor, claim_id)
    cfg = rules_config()["document_uploads"].get(doc_type)
    if cfg is None:
        raise ServiceError(f"Unknown document type: {doc_type}")
    require_role(actor, *cfg["roles"])
    require_status(claim, *cfg["statuses"])
    return add_document(claim_id=claim_id, actor=actor, doc_type=doc_type, filename=filename, data=data, mime=mime)


def apply_decision(claim: dict, result: dict, decision: str, corrected_verdict: str | None) -> None:
    """Record a person's accept/override of a document check on the document itself."""
    doc = next((d for d in claim.get("documents", []) if d.get("ai_result_id") == result["id"]), None)
    if doc is None:
        raise Conflict("No document on this claim uses that AI result")
    if decision == "overridden":
        if corrected_verdict not in ("pass", "fail"):
            raise ServiceError("Overriding a document check needs the corrected verdict (pass or fail)")
        doc["verdict"] = corrected_verdict
    else:
        doc["verdict"] = _computed_verdict(doc)
    doc.update(decision=decision, decided_by=result["decided_by"], decided_at=now_iso())


# --- checklist -----------------------------------------------------------------------------------

def _uploaded_status(docs: list[dict]) -> str:
    if not docs:
        return "missing"
    if any(d["verdict"] == "fail" and d.get("decision") for d in docs):
        return "fail"
    if any(d.get("decision") is None for d in docs):
        return "awaiting review"
    return "pass" if all(d["verdict"] == "pass" for d in docs) else "fail"


def checklist(claim: dict) -> list[dict]:
    conditions = {"reimbursement"} if claim.get("sub_type") == "reimbursement" else set()
    items = []
    by_id = {}
    for spec in rules.mandatory_documents(claim["claim_type"], conditions):
        docs = [d for d in claim.get("documents", []) if d["doc_type"] == spec["id"]]
        if docs and not spec.get("multiple"):
            docs = docs[-1:]          # one RC, one DL: a replacement upload supersedes the earlier file
        source = spec.get("satisfied_by")
        if source == "fnol":
            status, note = ("pass" if claim.get("fnol") else "missing"), "Confirmed FNOL summary"
        elif source == "pas":
            status, note = ("pass" if claim.get("claim_no") else "missing"), "Policy record in PAS"
        elif source == "garage_estimate":
            est = current_estimate(claim)
            garage = (claim.get("garage") or {}).get("name", "the garage")
            status = "pass" if est else "missing"
            note = f"{est['id']} from {garage}" if est else f"Waiting for {garage}"
        elif source == "dl":
            status, note = None, "Covered by the driver's licence"
        else:
            status, note = _uploaded_status(docs), None
        item = {"id": spec["id"], "label": spec["label"], "status": status, "note": note,
                "source": source or "upload", "uploader": spec.get("uploader", "customer"),
                "required_by": spec.get("required_by", "evidence"), "documents": [d["id"] for d in docs]}
        items.append(item)
        by_id[spec["id"]] = item
    for item in items:
        if item["source"] == "dl":
            item["status"] = by_id["dl"]["status"] if "dl" in by_id else "missing"
    return items


def current_estimate(claim: dict) -> dict | None:
    live = [e for e in claim.get("estimates", []) if e["status"] == "submitted"]
    return live[-1] if live else None


def customer_documents_ready(claim: dict) -> tuple[bool, list[str]]:
    """Before registration: every document the customer uploaded at FNOL has passed and a person (claims ops) has
    accepted or overridden its check. The garage estimate comes after registration."""
    gaps = [f"{i['label']}: {i['status']}" for i in checklist(claim)
            if i["source"] == "upload" and i["uploader"] == "customer" and i["required_by"] == "evidence"
            and i["status"] != "pass"]
    return (not gaps, gaps)


def evidence_ready(claim: dict) -> tuple[bool, list[str]]:
    gaps = [f"{i['label']}: {i['status']}" for i in checklist(claim)
            if i["required_by"] == "evidence" and i["status"] != "pass"]
    return (not gaps, gaps)


def complete(actor: Actor, claim_id: str) -> dict:
    """Claims ops sends the claim to triage once every mandatory document has passed and been accepted."""
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    require_status(claim, "evidence_pending")
    ready, gaps = evidence_ready(claim)
    if not ready:
        raise Conflict("Evidence is not complete: " + "; ".join(gaps))
    return move(claim_id, "under_triage", actor, {"checklist": "all mandatory documents passed and accepted"})
