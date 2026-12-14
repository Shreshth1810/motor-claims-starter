"""FNOL intake: the customer's chat, photo attachments, confirmation (opens the claim) and automatic reporter
verification against mock PAS.

Before a claim exists the chat is stateless: the browser resends every turn, AI results are stored without a
claim id, and photos wait in storage/uploads/fnol/<fnol id>/. On confirmation they are attached to the claim.
"""
from __future__ import annotations

import mimetypes
import shutil
from datetime import date, datetime, time

from src.adapters import get_pas
from src.ai import tasks
from src.ai.schemas import FileRef
from src.core import rules, store, timeutil, workflow
from src.core.config import uploads_dir
from src.core.normalise import mobile_key
from src.services import evidence
from src.services.common import (
    Actor, Conflict, Forbidden, NotFound, ServiceError, event, new_id, now_iso, rel_path, require_role, safe_name,
    save_file,
)

REQUIRED_FIELDS = ("loss_date", "loss_time", "location", "description", "vehicle_no", "driver_name")


def _fnol_folder(fnol_id: str):
    return uploads_dir() / "fnol" / safe_name(fnol_id)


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

    pas = get_pas()
    policy = pas.find_policy(vehicle_no=fields["vehicle_no"])
    if policy is None:
        raise NotFound(f"No policy found in PAS for vehicle {fields['vehicle_no']}")
    if policy["policy_no"] != actor.linked.get("policy_no"):
        raise Forbidden("This vehicle is not on your policy")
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

    # Chat photos become damage-photo documents; each gets the AI document check.
    folder = _fnol_folder(fnol_id)
    if folder.exists():
        for path in sorted(folder.iterdir()):
            data = path.read_bytes()
            evidence.add_document(claim_id=cid, actor=actor, doc_type="damage_photos", filename=path.name[7:],
                                  data=data, mime=mimetypes.guess_type(path.name)[0], source="fnol_chat")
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
