"""Claims API (read-only in Milestone 0; Case 1 adds the actions)."""
from fastapi import APIRouter, HTTPException, Request

from src.api.deps import current_role, role_can_open
from src.core import store
from src.core.workflow import get_workflow

router = APIRouter(prefix="/api", tags=["claims"])


def _internal_role(request: Request) -> str:
    """The internal claims list and workspace are for roles whose nav has Claims (not the customer)."""
    role = current_role(request)
    if not role_can_open(role, "/claims"):
        raise HTTPException(status_code=403, detail=f"Role {role!r} may not view the internal claims list")
    return role


@router.get("/claims")
def list_claims(request: Request, mine: bool = False):
    role = _internal_role(request)
    statuses = get_workflow().statuses_owned_by(role) if mine else None
    return store.list_claims(statuses)


@router.get("/claims/{claim_id}")
def get_claim(claim_id: str, request: Request):
    role = _internal_role(request)
    claim = store.get_claim(claim_id)
    if claim is None:
        raise HTTPException(status_code=404, detail="Claim not found")
    return {
        "claim": claim,
        "events": store.list_events(claim_id),
        "ai_results": store.list_ai_results(claim_id),
        "allowed_actions": get_workflow().allowed_targets(claim["status"], role),
    }


@router.get("/config/flow")
def flow():
    wf = get_workflow()
    return {"stages": wf.stages, "statuses": wf.statuses, "roles": wf.roles, "transitions": wf.transitions}
