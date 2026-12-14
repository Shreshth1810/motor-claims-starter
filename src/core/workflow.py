"""Workflow engine. Loads config/flow.yaml and is the only code that changes a claim's status.

Every move checks that the transition exists, that the actor's role may make it, and that required details
are given, then updates the claim and writes a claim_events row in the same database transaction.
"""
from __future__ import annotations

import secrets
from datetime import timedelta
from functools import lru_cache

from src.core import store, timeutil
from src.core.config import flow_config, settings


class WorkflowError(Exception):
    """Base class for every refused workflow action."""


class UnknownStatus(WorkflowError):
    pass


class UnknownRole(WorkflowError):
    pass


class TransitionNotAllowed(WorkflowError):
    pass


class RoleNotAllowed(WorkflowError):
    pass


class MissingDetail(WorkflowError):
    pass


class ClaimNotFound(WorkflowError):
    pass


class Workflow:
    def __init__(self, flow: dict | None = None):
        self.flow = flow or flow_config()
        self.roles: dict = self.flow["roles"]
        self.system_actor: str = self.flow["system_actor"]
        self.stages: list[str] = self.flow["stages"]
        self.statuses: dict = self.flow["statuses"]
        self.initial_status: str = self.flow["initial_status"]
        self.open_roles: list[str] = self.flow["open_roles"]
        self.transitions: list[dict] = self.flow["transitions"]
        self._validate()

    def _validate(self) -> None:
        if self.initial_status not in self.statuses:
            raise UnknownStatus(f"initial_status {self.initial_status!r} is not a status")
        for key, st in self.statuses.items():
            if st["stage"] not in self.stages:
                raise WorkflowError(f"Status {key!r} has unknown stage {st['stage']!r}")
            for role in st.get("owner", []):
                if role not in self.roles:
                    raise UnknownRole(f"Status {key!r} has unknown owner role {role!r}")
        for t in self.transitions:
            for end in (t["from"], t["to"]):
                if end not in self.statuses:
                    raise UnknownStatus(f"Transition uses unknown status {end!r}")
            for role in t["roles"]:
                if role not in self.roles:
                    raise UnknownRole(f"Transition {t['from']}->{t['to']} has unknown role {role!r}")

    # --- lookups ---------------------------------------------------------------------------------

    def status(self, key: str) -> dict:
        if key not in self.statuses:
            raise UnknownStatus(f"Unknown status: {key!r}")
        return self.statuses[key]

    def label(self, key: str) -> str:
        return self.status(key)["label"]

    def stage_of(self, status: str) -> str:
        return self.status(status)["stage"]

    def stage_index(self, status: str) -> int:
        return self.stages.index(self.stage_of(status))

    def owner_roles(self, status: str) -> list[str]:
        return list(self.status(status).get("owner", []))

    def statuses_owned_by(self, role: str) -> list[str]:
        return [k for k, v in self.statuses.items() if role in v.get("owner", [])]

    def _check_actor(self, role: str) -> None:
        if role != self.system_actor and role not in self.roles:
            raise UnknownRole(f"Unknown role: {role!r}")

    def find_transition(self, from_status: str, to_status: str) -> dict:
        self.status(from_status)
        self.status(to_status)
        for t in self.transitions:
            if t["from"] == from_status and t["to"] == to_status:
                return t
        raise TransitionNotAllowed(
            f"A claim cannot move from {self.label(from_status)} to {self.label(to_status)}"
        )

    def role_may(self, transition: dict, role: str) -> bool:
        if role == self.system_actor:
            return bool(transition.get("auto"))
        return role in transition["roles"]

    def allowed_targets(self, status: str, role: str) -> list[str]:
        """Statuses this role may move a claim to from `status` (drives the action bar)."""
        self.status(status)
        self._check_actor(role)
        return [t["to"] for t in self.transitions if t["from"] == status and self.role_may(t, role)]

    def check(self, from_status: str, to_status: str, role: str, detail: dict | None = None) -> dict:
        """Raise a WorkflowError if the move is not allowed; return the transition definition."""
        self._check_actor(role)
        t = self.find_transition(from_status, to_status)
        if not self.role_may(t, role):
            who = ", ".join(self.roles[r]["label"] for r in t["roles"])
            raise RoleNotAllowed(
                f"Role {role!r} may not move a claim from {self.label(from_status)} to "
                f"{self.label(to_status)} (allowed: {who}{' or system' if t.get('auto') else ''})"
            )
        missing = [k for k in t.get("requires", []) if not (detail or {}).get(k)]
        if missing:
            raise MissingDetail(
                f"Moving to {self.label(to_status)} needs: {', '.join(missing)}"
            )
        return t

    def _stamp_sla(self, doc: dict, status: str) -> None:
        """Record when the claim entered this status and when its status SLA (flow.yaml sla_hours) is due."""
        entered = timeutil.now()
        hours = self.status(status).get("sla_hours")
        sla = dict(doc.get("sla") or {})
        sla.update(status_entered_at=entered.isoformat(timespec="seconds"),
                   status_due_at=(entered + timedelta(hours=hours)).isoformat(timespec="seconds") if hours else None)
        doc["sla"] = sla

    # --- actions ---------------------------------------------------------------------------------

    def open_claim(self, doc: dict, actor_role: str, actor_name: str, detail: dict | None = None) -> dict:
        """Create a claim at the initial status with an internal intimation reference as its id."""
        self._check_actor(actor_role)
        if actor_role != self.system_actor and actor_role not in self.open_roles:
            raise RoleNotAllowed(f"Role {actor_role!r} may not open a claim")
        prefix = settings()["intimation_ref_prefix"]
        claim_id = f"{prefix}-{secrets.token_hex(4).upper()}"
        status = self.initial_status
        stage = self.stage_of(status)
        doc = dict(doc)
        self._stamp_sla(doc, status)
        with store.connect() as conn:
            store._insert_claim(conn, claim_id, status, stage, doc)
            store.add_event(claim_id, "created", actor_role, actor_name, to_status=status,
                            detail=detail or {}, conn=conn)
        return store.get_claim(claim_id)

    def transition(
        self, claim_id: str, to_status: str, actor_role: str, actor_name: str, detail: dict | None = None,
    ) -> dict:
        """Move a claim to a new status. Raises a WorkflowError if the move is not allowed."""
        claim = store.get_claim(claim_id)
        if claim is None:
            raise ClaimNotFound(f"Claim {claim_id} not found")
        from_status = claim["status"]
        self.check(from_status, to_status, actor_role, detail)
        stage = self.stage_of(to_status)
        doc = {k: v for k, v in claim.items()}
        self._stamp_sla(doc, to_status)
        if to_status == "rejected":
            doc["rejection"] = {"reason": detail["reason"], "rule": detail["rule"], "by": actor_name}
        with store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute("SELECT status FROM claims WHERE id = ?", (claim_id,)).fetchone()
            if current["status"] != from_status:   # someone moved it in the meantime
                raise TransitionNotAllowed(f"Claim {claim_id} changed status while this action was running")
            store._set_status(conn, claim_id, to_status, stage, doc)
            store.add_event(claim_id, "status_change", actor_role, actor_name, from_status=from_status,
                            to_status=to_status, detail=detail or {}, conn=conn)
        return store.get_claim(claim_id)


@lru_cache(maxsize=1)
def get_workflow() -> Workflow:
    return Workflow()


def transition(claim_id: str, to_status: str, actor_role: str, actor_name: str, detail: dict | None = None) -> dict:
    """Module-level shortcut: the one function that moves a claim to a new status."""
    return get_workflow().transition(claim_id, to_status, actor_role, actor_name, detail)
