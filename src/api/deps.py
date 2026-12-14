"""Shared request helpers: current role from the role-picker cookie, the demo user, and role checks."""
from __future__ import annotations

from fastapi import HTTPException, Request

from src.core import store
from src.core.config import settings
from src.core.workflow import get_workflow

ROLE_COOKIE = "role"
USER_COOKIE = "user"


def current_role(request: Request) -> str:
    role = request.cookies.get(ROLE_COOKIE)
    roles = get_workflow().roles
    return role if role in roles else settings()["default_role"]


def role_users(role: str) -> list[dict]:
    """Every demo user who holds this role, the role's default user first."""
    default = get_workflow().roles[role]["demo_user"]
    users = [u for u in store.list_rows("users") if u.get("role") == role]
    return sorted(users, key=lambda u: (u["id"] != default, u["id"]))


def demo_user(role: str, request: Request | None = None) -> dict:
    """The person acting in a role: the one picked (user cookie) if they hold the role, else the role's
    default demo user (a fallback if the database is not seeded)."""
    cfg = get_workflow().roles[role]
    picked = request.cookies.get(USER_COOKIE) if request is not None else None
    if picked and picked != cfg["demo_user"]:
        user = store.get_row("users", picked)
        if user and user.get("role") == role:
            return user
    user = store.get_row("users", cfg["demo_user"])
    return user or {"id": cfg["demo_user"], "name": cfg["label"], "role": role, "title": cfg["label"]}


def actor_for(request: Request):
    """The acting person: the role from the role picker and the person picked in it."""
    from src.services.common import Actor
    role = current_role(request)
    user = demo_user(role, request)
    return Actor(role=role, name=user["name"], user=user)


def home_path(role: str) -> str:
    return get_workflow().roles[role]["nav"][0]["path"]


def role_can_open(role: str, path: str) -> bool:
    """A page is open to a role if it is in the role's nav (claim workspaces follow the Claims item)."""
    nav_paths = [item["path"] for item in get_workflow().roles[role]["nav"]]
    if path.startswith("/claims/"):
        return "/claims" in nav_paths
    return path in nav_paths


def require_role(request: Request, *roles: str) -> str:
    role = current_role(request)
    if role not in roles:
        raise HTTPException(status_code=403, detail=f"Role {role!r} may not do this")
    return role


def format_inr(value) -> str:
    """Indian digit grouping: 1250000 -> 'Rs 12,50,000'."""
    if value is None or value == "":
        return "-"
    exact = round(float(value), 2)
    paise = round(abs(exact) * 100) % 100
    amount = int(abs(exact))
    sign = "-" if exact < 0 else ""
    digits = str(amount)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups) + "," + tail
    return f"{sign}₹{digits}" + (f".{paise:02d}" if paise else "")
