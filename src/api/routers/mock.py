"""Mock systems console API: read the mock PAS, CMS, IIB, bank and reference tables; force bank outcomes."""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from src.adapters import AdapterError, get_bank
from src.api.deps import require_role
from src.core import store

router = APIRouter(prefix="/api/mock", tags=["mock systems"])

READABLE = ["policies", "vehicles", "cms_claims", "iib_history", "payments_bank", "garages", "surveyors",
            "parts_catalogue", "users"]


class OutcomeIn(BaseModel):
    outcome: str


@router.get("/bank/next-outcome")
def get_next_outcome(request: Request):
    require_role(request, "claims_ops")
    return {"outcome": get_bank().next_outcome()}


@router.post("/bank/next-outcome")
def set_next_outcome(body: OutcomeIn, request: Request):
    require_role(request, "claims_ops")
    try:
        get_bank().set_next_outcome(body.outcome)
    except AdapterError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"outcome": body.outcome}


@router.get("/{table}")
def list_table(table: str, request: Request):
    require_role(request, "claims_ops")
    if table not in READABLE:
        raise HTTPException(status_code=404, detail=f"No mock table {table!r}")
    return store.list_rows(table)
