"""Role picker: no passwords, the chosen role is kept in a cookie."""
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from typing import Optional

from src.api.deps import ROLE_COOKIE, USER_COOKIE, current_role, demo_user, home_path, role_users
from src.core import store
from src.core.workflow import get_workflow

router = APIRouter(prefix="/api/session", tags=["session"])


class SignInIn(BaseModel):
    first_name: str
    last_name: str
    mobile: str


class RoleIn(BaseModel):
    role: str
    user_id: Optional[str] = None     # a person who holds the role; omitted means the role's default user


@router.get("")
def get_session(request: Request):
    role = current_role(request)
    wf = get_workflow()
    return {
        "role": role,
        "user": demo_user(role, request),
        "users": [{"id": u["id"], "name": u["name"], "title": u.get("title", "")} for u in role_users(role)],
        "home": home_path(role),
        "roles": [{"id": r, "label": v["label"]} for r, v in wf.roles.items()],
    }


@router.post("/role")
def set_role(body: RoleIn, response: Response):
    if body.role not in get_workflow().roles:
        raise HTTPException(status_code=400, detail=f"Unknown role {body.role!r}")
    user = demo_user(body.role)
    if body.user_id:
        picked = store.get_row("users", body.user_id)
        if not picked or picked.get("role") != body.role:
            raise HTTPException(status_code=400, detail=f"{body.user_id!r} is not a {body.role} user")
        user = picked
    response.set_cookie(ROLE_COOKIE, body.role, httponly=True, samesite="lax")
    response.set_cookie(USER_COOKIE, user["id"], httponly=True, samesite="lax")
    # Picking "Customer" in the role picker leads to the sign-in page (name and mobile find the policy).
    home = "/sign-in" if body.role == "customer" and not body.user_id else home_path(body.role)
    return {"role": body.role, "user": user, "home": home}


@router.post("/customer")
def customer_sign_in(body: SignInIn, response: Response):
    """Customer sign-in: first name, last name and mobile matched against the policy holder in mock PAS."""
    from src.services import identity
    from src.services.common import ServiceError
    try:
        found = identity.sign_in(body.first_name, body.last_name, body.mobile)
    except ServiceError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))
    user, policy = found["user"], found["policy"]
    response.set_cookie(ROLE_COOKIE, "customer", httponly=True, samesite="lax")
    response.set_cookie(USER_COOKIE, user["id"], httponly=True, samesite="lax")
    vehicle = policy.get("vehicle") or {}
    return {"user": user, "home": "/report",
            "policy": {"policy_no": policy["policy_no"], "vehicle_no": policy["vehicle_no_display"],
                       "vehicle": f"{vehicle.get('make', '')} {vehicle.get('model', '')}".strip(),
                       "end_date": policy["end_date"]}}
