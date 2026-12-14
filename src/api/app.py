"""FastAPI app: REST under /api and the server-rendered screens (Jinja2)."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from src.api.deps import current_role, demo_user, format_inr, home_path, role_can_open
from src.api.routers import claims, mock, session
from src.adapters import get_bank
from src.core import store, timeutil
from src.core.config import raw_yaml_text, settings
from src.core.workflow import get_workflow

UI_DIR = Path(__file__).resolve().parents[1] / "ui"

TABS = ["Summary", "Policy & coverage", "Documents", "Survey", "Assessment & repair",
        "Investigation (SIU and legal)", "Adjudication", "Payments", "Timeline & audit"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    store.init_db()          # creates empty tables if the database has not been seeded yet
    yield


app = FastAPI(title="Motor Claims POC", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=UI_DIR / "static"), name="static")
templates = Jinja2Templates(directory=UI_DIR / "templates")
templates.env.filters["inr"] = format_inr

app.include_router(session.router)
app.include_router(claims.router)
app.include_router(mock.router)


def _page(request: Request, template: str, status_code: int = 200, **ctx) -> HTMLResponse:
    role = current_role(request)
    wf = get_workflow()
    base = {
        "app_name": settings()["app_name"],
        "app_subtitle": settings()["app_subtitle"],
        "role": role,
        "role_label": wf.roles[role]["label"],
        "roles": [{"id": r, "label": v["label"]} for r, v in wf.roles.items()],
        "nav": wf.roles[role]["nav"],
        "user": demo_user(role),
        "path": request.url.path,
    }
    return templates.TemplateResponse(request, template, {**base, **ctx}, status_code=status_code)


def _guard(request: Request) -> HTMLResponse | None:
    role = current_role(request)
    if not role_can_open(role, request.url.path):
        return _page(request, "forbidden.html", status_code=403, title="Not available for this role")
    return None


def _status_view(wf, status: str) -> dict:
    return {"key": status, "label": wf.label(status), "side": bool(wf.status(status).get("side"))}


@app.get("/", include_in_schema=False)
def index(request: Request):
    return RedirectResponse(home_path(current_role(request)))


@app.get("/queue", response_class=HTMLResponse, include_in_schema=False)
def queue(request: Request):
    if (denied := _guard(request)):
        return denied
    wf = get_workflow()
    role = current_role(request)
    owned = wf.statuses_owned_by(role)
    return _page(request, "queue.html", title="My work queue", claims=store.list_claims(owned),
                 owned_statuses=[_status_view(wf, s) for s in owned])


@app.get("/claims", response_class=HTMLResponse, include_in_schema=False)
def claims_list(request: Request):
    if (denied := _guard(request)):
        return denied
    wf = get_workflow()
    rows = [{**c, "status_label": wf.label(c["status"])} for c in store.list_claims()]
    return _page(request, "claims.html", title="Claims", claims=rows)


@app.get("/claims/{claim_id}", response_class=HTMLResponse, include_in_schema=False)
def workspace(claim_id: str, request: Request):
    if (denied := _guard(request)):
        return denied
    wf = get_workflow()
    role = current_role(request)
    if claim_id == "preview":
        claim = {"id": "preview", "claim_no": None, "status": "intimated", "stage": "Intake",
                 "claim_type": None, "owner": None, "risk_band": None, "preview": True}
        events, ai_results = [], []
    else:
        claim = store.get_claim(claim_id)
        if claim is None:
            return _page(request, "forbidden.html", status_code=404, title="Claim not found")
        events, ai_results = store.list_events(claim_id), store.list_ai_results(claim_id)
    current = wf.stage_index(claim["status"])
    stages = [{"name": s, "state": "done" if i < current else "current" if i == current else "todo"}
              for i, s in enumerate(wf.stages)]
    actions = [_status_view(wf, s) for s in wf.allowed_targets(claim["status"], role)]
    return _page(request, "workspace.html", title=claim.get("claim_no") or claim["id"], claim=claim,
                 status_label=wf.label(claim["status"]), sla_hours=wf.status(claim["status"]).get("sla_hours"),
                 stages=stages, tabs=TABS, actions=actions, events=events, ai_results=ai_results)


@app.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
def dashboard(request: Request):
    if (denied := _guard(request)):
        return denied
    wf = get_workflow()
    all_claims = store.list_claims()
    by_stage = {s: 0 for s in wf.stages}
    for c in all_claims:
        by_stage[c["stage"]] = by_stage.get(c["stage"], 0) + 1
    return _page(request, "dashboard.html", title="Dashboard", by_stage=by_stage, total=len(all_claims))


@app.get("/rules", response_class=HTMLResponse, include_in_schema=False)
def rules_page(request: Request):
    if (denied := _guard(request)):
        return denied
    files = [(name, raw_yaml_text(name)) for name in ("flow.yaml", "rules.yaml", "llm_providers.yaml", "settings.yaml")]
    return _page(request, "rules.html", title="Rules & config", files=files)


@app.get("/mock", response_class=HTMLResponse, include_in_schema=False)
def mock_console(request: Request):
    if (denied := _guard(request)):
        return denied
    vehicles = {v["id"]: v for v in store.list_rows("vehicles")}
    policies = [{**p, "vehicle": vehicles.get(p["vehicle_no"], {})} for p in store.list_rows("policies")]
    return _page(
        request, "mock_console.html", title="Mock systems",
        policies=policies, cms_claims=store.list_rows("cms_claims"), iib=store.list_rows("iib_history"),
        payments=store.list_rows("payments_bank"), garages=store.list_rows("garages"),
        surveyors=store.list_rows("surveyors"), parts=store.list_rows("parts_catalogue"),
        users=store.list_rows("users"), bank_next=get_bank().next_outcome(), outcomes=get_bank().OUTCOMES,
        today=timeutil.today().isoformat(),
    )


@app.get("/page/{slug}", response_class=HTMLResponse, include_in_schema=False)
def placeholder(slug: str, request: Request):
    if (denied := _guard(request)):
        return denied
    item = next(i for i in get_workflow().roles[current_role(request)]["nav"] if i["path"] == request.url.path)
    return _page(request, "placeholder.html", title=item["label"])
