"""Role picker: no passwords, the chosen role is kept in a cookie."""
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from src.api.deps import ROLE_COOKIE, current_role, demo_user, home_path
from src.core.workflow import get_workflow

router = APIRouter(prefix="/api/session", tags=["session"])


class RoleIn(BaseModel):
    role: str


@router.get("")
def get_session(request: Request):
    role = current_role(request)
    wf = get_workflow()
    return {
        "role": role,
        "user": demo_user(role),
        "home": home_path(role),
        "roles": [{"id": r, "label": v["label"]} for r, v in wf.roles.items()],
    }


@router.post("/role")
def set_role(body: RoleIn, response: Response):
    if body.role not in get_workflow().roles:
        raise HTTPException(status_code=400, detail=f"Unknown role {body.role!r}")
    response.set_cookie(ROLE_COOKIE, body.role, httponly=True, samesite="lax")
    return {"role": body.role, "user": demo_user(body.role), "home": home_path(body.role)}
