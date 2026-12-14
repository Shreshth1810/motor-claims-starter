"""Shared helpers for the claim services: the acting person, errors, access checks, files and lookups."""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from src.ai import tasks
from src.core import rules, store, timeutil, workflow
from src.core.config import uploads_dir


@dataclass
class Actor:
    role: str
    name: str
    user: dict = field(default_factory=dict)

    @property
    def linked(self) -> dict:
        return self.user.get("linked") or {}


class ServiceError(Exception):
    status = 400


class NotFound(ServiceError):
    status = 404


class Forbidden(ServiceError):
    status = 403


class Conflict(ServiceError):
    status = 409


# --- claims --------------------------------------------------------------------------------------

def load_claim(claim_id: str) -> dict:
    claim = store.get_claim(claim_id)
    if claim is None:
        raise NotFound(f"Claim {claim_id} not found")
    return claim


def can_view(actor: Actor, claim: dict) -> bool:
    """Customers see their own policy's claims, garages the claims sent to them, internal roles every claim."""
    if actor.role == "customer":
        return (claim.get("policy") or {}).get("policy_no") == actor.linked.get("policy_no")
    if actor.role == "garage":
        return (claim.get("garage") or {}).get("id") == actor.linked.get("garage_id")
    return True


def claim_for(actor: Actor, claim_id: str) -> dict:
    claim = load_claim(claim_id)
    if not can_view(actor, claim):
        raise Forbidden("This claim is not available to you")
    return claim


def require_role(actor: Actor, *roles: str) -> None:
    if actor.role not in roles:
        raise Forbidden(f"Role {actor.role!r} may not do this")


def require_status(claim: dict, *statuses: str) -> None:
    if claim["status"] not in statuses:
        wf = workflow.get_workflow()
        expected = " or ".join(wf.label(s) for s in statuses)
        raise Conflict(f"Claim is {wf.label(claim['status'])}; this needs {expected}")


def move(claim_id: str, to_status: str, actor: Actor, detail: dict | None = None) -> dict:
    return workflow.transition(claim_id, to_status, actor.role, actor.name, detail)


def event(claim_id: str, kind: str, actor: Actor, detail: dict | None = None) -> None:
    store.add_event(claim_id, kind, actor.role, actor.name, detail=detail)


def require_decided(result_id: str | None, what: str) -> dict:
    """AI recommends, humans decide: refuse to act on an AI result nobody has accepted or overridden."""
    if not result_id:
        raise Conflict(f"Run the {what} first")
    result = store.get_ai_result(result_id)
    if result is None:
        raise NotFound(f"AI result {result_id} not found")
    if result["decision"] is None:
        raise Conflict(f"Accept or override the AI {what} before going on")
    return result


def decide_ai(result_id: str, decision: str, actor: Actor, note: str | None = None) -> dict:
    return tasks.record_decision(result_id, decision, actor.role, actor.name, note)


def now_iso() -> str:
    return timeutil.now_iso()


def new_id(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(4).upper()}"


# --- files ---------------------------------------------------------------------------------------

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def safe_name(filename: str) -> str:
    name = _SAFE.sub("_", Path(filename or "file").name).strip("._") or "file"
    return name[:80]


def max_upload_bytes() -> int:
    return int(rules.rules_config()["uploads"]["max_mb"]) * 1024 * 1024


def save_file(folder: Path, filename: str, data: bytes) -> Path:
    if len(data) > max_upload_bytes():
        raise ServiceError(f"File is larger than {rules.rules_config()['uploads']['max_mb']} MB")
    if not data:
        raise ServiceError("File is empty")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{secrets.token_hex(3)}_{safe_name(filename)}"
    path.write_bytes(data)
    return path


def claim_folder(claim_id: str) -> Path:
    return uploads_dir() / safe_name(claim_id)


def rel_path(path: Path) -> str:
    return path.relative_to(uploads_dir()).as_posix()


def abs_path(rel: str) -> Path:
    path = (uploads_dir() / rel).resolve()
    if uploads_dir().resolve() not in path.parents:
        raise Forbidden("Bad file path")
    return path


# --- lookups -------------------------------------------------------------------------------------

def parts_by_id() -> dict[str, dict]:
    return {p["id"]: p for p in store.list_rows("parts_catalogue")}


def loss_date(claim: dict) -> date:
    return date.fromisoformat(claim["loss"]["date"])


def vehicle_age_months(claim: dict) -> int:
    return rules.vehicle_age_months(date.fromisoformat(claim["vehicle"]["registration_date"]), loss_date(claim))
