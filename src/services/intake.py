"""FNOL intake: the customer's chat, photo attachments, the mandatory documents, confirmation (opens the claim)
and automatic reporter verification against mock PAS.

Before a claim exists the chat is stateless: the browser resends every turn, AI results are stored without a
claim id, chat photos wait in storage/uploads/fnol/<fnol id>/ and the documents in .../<fnol id>/<doc type>/.
The customer cannot confirm until every mandatory customer document (RC, DL, damage photos or video) is there.
On confirmation they are attached to the claim and each gets the AI document check; claims ops then accepts or
overrides each check before registering the claim.
"""
from __future__ import annotations

import mimetypes
import shutil
from datetime import date, datetime, time

from src.adapters import get_pas
from src.ai import tasks
from src.ai.schemas import FileRef
from src.core import rules, store, timeutil, workflow
from src.core.config import rules_config, uploads_dir
from src.core.normalise import mobile_key
from src.services import evidence
from src.services.common import (
    Actor, Conflict, Forbidden, NotFound, ServiceError, event, new_id, now_iso, rel_path, require_role, safe_name,
    save_file,
)

REQUIRED_FIELDS = ("loss_date", "loss_time", "location", "description", "vehicle_no", "driver_name")


def _fnol_folder(fnol_id: str):
    return uploads_dir() / "fnol" / safe_name(fnol_id)


def fnol_documents(claim_type: str = "od") -> list[dict]:
    """The documents the customer uploads when reporting: the claim type's mandatory items that are customer
    uploads needed for evidence (rules.yaml mandatory_documents + document_uploads). For OD: RC, DL, damage media."""
    uploads = rules_config()["document_uploads"]
    out = []
    for spec in rules.mandatory_documents(claim_type):
        cfg = uploads.get(spec["id"])
        if (spec.get("satisfied_by") or spec.get("uploader", "customer") != "customer"
                or spec.get("required_by", "evidence") != "evidence" or not cfg or "customer" not in cfg["roles"]):
            continue
        out.append({"id": spec["id"], "label": spec["label"], "accept": cfg.get("accept", "*/*"),
                    "multiple": bool(spec.get("multiple"))})
    return out


def _accepts(accept: str, mime: str) -> bool:
    for pattern in (a.strip() for a in accept.split(",")):
        if pattern in ("*/*", mime) or (pattern.endswith("/*") and mime.startswith(pattern[:-1])):
            return True
    return False


def staged_documents(fnol_id: str | None) -> dict[str, list[str]]:
    """Files waiting for the claim, by document type. Chat photos count as damage photos."""
    out: dict[str, list[str]] = {d["id"]: [] for d in fnol_documents()}
    if not fnol_id:
        return out
    folder = _fnol_folder(fnol_id)
    if not folder.exists():
        return out
    for path in sorted(folder.iterdir()):
        if path.is_file():
            out.setdefault("damage_photos", []).append(path.name[7:])
        elif path.is_dir():
            out.setdefault(path.name, []).extend(f.name[7:] for f in sorted(path.iterdir()) if f.is_file())
    return out


def upload_document(actor: Actor, fnol_id: str | None, doc_type: str, filename: str, data: bytes,
                    mime: str | None) -> dict:
    """The customer adds one of the mandatory documents while reporting. Checked by AI once the claim opens."""
    require_role(actor, "customer")
    spec = next((d for d in fnol_documents() if d["id"] == doc_type), None)
    if spec is None:
        raise ServiceError(f"{doc_type} is not a document you upload when reporting a claim")
    mime = mime or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    if not _accepts(spec["accept"], mime):
        raise ServiceError(f"{spec['label']}: this file type ({mime}) is not accepted")
    fnol_id = fnol_id or new_id("FNOL")
    folder = _fnol_folder(fnol_id) / safe_name(doc_type)
    if not spec["multiple"] and folder.exists():
        shutil.rmtree(folder, ignore_errors=True)            # one RC, one DL: a new file replaces the old one
    save_file(folder, filename, data)
    return {"fnol_id": fnol_id, "doc_type": doc_type, "documents": staged_documents(fnol_id)}


def upload_photo(actor: Actor, fnol_id: str | None, filename: str, data: bytes, mime: str | None) -> dict:
    require_role(actor, "customer")
    mime = mime or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    if not (mime.startswith("image/") or mime.startswith("video/")):
        raise ServiceError("Attach photos or a video")
    fnol_id = fnol_id or new_id("FNOL")
    path = save_file(_fnol_folder(fnol_id), filename, data)
    return {"fnol_id": fnol_id, "file": path.name, "mime_type": mime, "name": filename}


def chat(actor: Actor, turns: list[dict], fnol_id: str | None = None, files: list[str] | None = None) -> dict:
    """One chat turn. `files` names photos attached since the last turn (from upload_photo)."""
    require_role(actor, "customer")
    fnol_id = fnol_id or new_id("FNOL")
    refs = []
    for name in files or []:
        path = _fnol_folder(fnol_id) / safe_name(name)
        if not path.exists():
            raise NotFound(f"Attached file {name} not found")
        refs.append(FileRef(path=str(path), mime_type=mimetypes.guess_type(path.name)[0] or "image/jpeg", ref=name))
    policy = get_pas().find_policy(policy_no=actor.linked["policy_no"]) if actor.linked.get("policy_no") else None
    result = tasks.intake_chat({
        "turns": turns, "channel": "app", "files": refs,
        "known_vehicle_no": policy["vehicle_no_display"] if policy else None,
    })
    return {"fnol_id": fnol_id, "result": result}


def _parse_loss(fields: dict) -> datetime:
    try:
        d = date.fromisoformat(fields["loss_date"])
        t = time.fromisoformat(fields["loss_time"])
    except (TypeError, ValueError):
        raise ServiceError("Loss date must be YYYY-MM-DD and time HH:MM")
    at = datetime.combine(d, t, tzinfo=timeutil.IST)
    if at > timeutil.now():
        raise ServiceError("The loss date and time cannot be in the future")
    return at


def confirm(actor: Actor, fnol_id: str, ai_result_ids: list[str], fields: dict, garage_id: str) -> dict:
    """The customer confirms the summary: the claim opens at Intimated, then the system verifies the reporter."""
    require_role(actor, "customer")
    if not ai_result_ids:
        raise ServiceError("Chat with the assistant before confirming")
    results = [store.get_ai_result(rid) for rid in ai_result_ids]
    if any(r is None or r["task"] != "intake_chat" or r["claim_id"] for r in results):
        raise Conflict("These chat results are unknown or already belong to a claim")
    latest = results[-1]
    missing = [f for f in REQUIRED_FIELDS if not str(fields.get(f) or "").strip()]
    if missing:
        raise ServiceError(f"Please give: {', '.join(missing)}")
    loss_at = _parse_loss(fields)
    claim_type = latest["output"]["suggested_claim_type"]
    if fields.get("third_party_involved") or fields.get("injuries"):
        raise Conflict("Claims with injuries or third parties are handled from Cases 14 and 15")
    if claim_type != "od":
        raise Conflict(f"Only own-damage claims are supported so far (assistant suggested {claim_type})")

    # The policy (and so the vehicle) was picked when the customer signed in with name and mobile.
    policy = get_pas().find_policy(policy_no=actor.linked.get("policy_no")) if actor.linked.get("policy_no") else None
    if policy is None:
        raise NotFound("No policy is linked to you: sign in with your name and mobile number first")
    fields = {**fields, "vehicle_no": policy["vehicle_no_display"]}
    staged = staged_documents(fnol_id)
    missing_docs = [d["label"] for d in fnol_documents() if not staged.get(d["id"])]
    if missing_docs:
        raise ServiceError(f"Please upload: {', '.join(missing_docs)}")
    garage = store.get_row("garages", garage_id) if garage_id else None
    if garage is None:
        raise ServiceError("Choose the garage your car is going to")
    if not garage["network"]:
        raise Conflict("Repair at a non-network garage (reimbursement) is handled from Case 7")

    vehicle = policy["vehicle"]
    intimated_at = timeutil.now()
    doc = {
        "claim_type": "od",
        "sub_type": "cashless",
        "channel": "app",
        "loss": {"date": loss_at.date().isoformat(), "time": loss_at.strftime("%H:%M"),
                 "at": loss_at.isoformat(timespec="minutes"), "location": fields["location"],
                 "description": fields["description"]},
        "intimated_at": intimated_at.isoformat(timespec="seconds"),
        "flags": {"late_intimation": rules.late_intimation(loss_at, intimated_at)},
        "reporter": {"name": actor.name, "mobile": actor.linked.get("mobile"), "relation": "insured",
                     "user_id": actor.user.get("id"), "verified": False},
        "driver": {"name": fields["driver_name"], "is_owner": bool(fields.get("driver_is_owner", True))},
        "injuries": bool(fields.get("injuries")),
        "third_party_involved": bool(fields.get("third_party_involved")),
        "police_informed": bool(fields.get("police_informed")),
        "policy": {k: policy.get(k) for k in ("policy_no", "holder_name", "mobile", "start_date", "end_date", "idv",
                                                 "ncb_pct", "addons", "voluntary_deductible", "pa_cover_owner_driver",
                                                 "product", "city")},
        "vehicle": {"reg_no": vehicle["reg_no"], **{k: vehicle.get(k) for k in (
            "make", "model", "variant", "body_type", "fuel", "engine_cc", "registration_date", "year",
            "chassis_no", "engine_no", "financier")}},
        "garage": {"id": garage["id"], "name": garage["name"], "network": garage["network"],
                   "city": garage["city"], "labour_rate_per_hour": garage["labour_rate_per_hour"]},
        "fnol": {"fnol_id": fnol_id, "ai_result_ids": ai_result_ids, "confirmed_at": now_iso(),
                 "summary": {k: fields.get(k) for k in REQUIRED_FIELDS}},
        "documents": [],
        "estimates": [],
        "payments": [],
        "owner": None,
    }
    claim = workflow.get_workflow().open_claim(doc, actor.role, actor.name, detail={"channel": "app"})
    cid = claim["id"]
    for rid in ai_result_ids:
        store.attach_ai_result(rid, cid)

    # The customer's confirmation is the human decision on the intake AI: overridden if they changed a fact.
    extracted = latest["output"]["extracted"]
    changed = [k for k in REQUIRED_FIELDS if str(extracted.get(k) or "") != str(fields.get(k) or "")]
    decision = "overridden" if changed else "accepted"
    tasks.record_decision(latest["id"], decision, actor.role, actor.name,
                          f"Customer changed: {', '.join(changed)}" if changed else "Customer confirmed the summary")

    # The documents and chat photos move onto the claim; each gets the AI document check. Claims ops accepts or
    # overrides every check before registering the claim.
    folder = _fnol_folder(fnol_id)
    if folder.exists():
        for path in sorted(folder.iterdir()):
            if path.is_file():
                files = [("damage_photos", path, "fnol_chat")]
            else:
                files = [(path.name, f, "fnol_upload") for f in sorted(path.iterdir()) if f.is_file()]
            for doc_type, f, source in files:
                evidence.add_document(claim_id=cid, actor=actor, doc_type=doc_type, filename=f.name[7:],
                                      data=f.read_bytes(), mime=mimetypes.guess_type(f.name)[0], source=source)
        shutil.rmtree(folder, ignore_errors=True)

    return verify_reporter(cid)


def verify_reporter(claim_id: str) -> dict:
    """Automatic verification: if the reporter's mobile matches the policy holder in PAS, the system moves the
    claim to Registered. Otherwise it waits for customer service (Case 2)."""
    claim = store.get_claim(claim_id)
    policy = get_pas().find_policy(policy_no=claim["policy"]["policy_no"])
    reporter_mobile = mobile_key(claim["reporter"].get("mobile") or "")
    if not reporter_mobile or reporter_mobile != policy["mobile"]:
        return claim
    claim["reporter"].update(verified=True, verified_by="system", verified_at=now_iso(),
                             verification="Reporter mobile matches the policy holder in PAS")
    store.save_claim(claim)
    system = Actor(workflow.get_workflow().system_actor, "auto-verification")
    event(claim_id, "reporter_verified", system, {"method": "mobile matches PAS policy holder"})
    return workflow.transition(claim_id, "registered", system.role, system.name,
                               {"reason": "Reporter mobile matches the policy holder in PAS; intake step skipped"})
