"""FastAPI app: REST under /api and the server-rendered screens (Jinja2)."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from src.api import examples, guide, views
from src.api.deps import actor_for, current_role, demo_user, format_inr, home_path, role_can_open, role_users
from src.api.routers import claims, mock, session
from src.adapters import AdapterError, get_bank, get_pas
from src.ai.provider import ProviderError
from src.core import store, timeutil
from src.core.rules import RulesError
from src.core.workflow import RoleNotAllowed, WorkflowError
from src.services import customer, intake, payment
from src.services.common import ServiceError, can_view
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

@app.exception_handler(ServiceError)
async def _service_error(request: Request, exc: ServiceError):
    return JSONResponse({"detail": str(exc)}, status_code=exc.status)


@app.exception_handler(WorkflowError)
async def _workflow_error(request: Request, exc: WorkflowError):
    return JSONResponse({"detail": str(exc)}, status_code=403 if isinstance(exc, RoleNotAllowed) else 409)


@app.exception_handler(AdapterError)
async def _adapter_error(request: Request, exc: AdapterError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(RulesError)
async def _rules_error(request: Request, exc: RulesError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(ProviderError)
async def _provider_error(request: Request, exc: ProviderError):
    return JSONResponse({"detail": f"AI provider: {exc}"}, status_code=502)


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
        "user": (user := demo_user(role, request)),
        "role_users": role_users(role),
        "path": request.url.path,
        "guide": guide.guide(role, request.path_params.get("claim_id") or request.query_params.get("claim"),
                             user.get("id")),
    }
    return templates.TemplateResponse(request, template, {**base, **ctx}, status_code=status_code)


def _guard(request: Request) -> HTMLResponse | None:
    role = current_role(request)
    if not role_can_open(role, request.url.path):
        return _page(request, "forbidden.html", status_code=403, title="Not available for this role")
    return None


def _status_view(wf, status: str) -> dict:
    return {"key": status, "label": wf.label(status), "side": bool(wf.status(status).get("side"))}


CASE1_ROLES = ["customer", "claims_ops", "garage", "finance"]


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def landing(request: Request):
    """Pick who to act as. The role that has the next step on the current claim is marked."""
    wf = get_workflow()
    g = guide.guide(current_role(request))
    next_by_role = {}
    for s in g["steps"]:
        next_by_role.setdefault(s["role"], s)
    cards = []
    for r, cfg in wf.roles.items():
        step = next_by_role.get(r)
        user = (store.get_row("users", step["user_id"]) if step and step.get("user_id") else None) or demo_user(r)
        cards.append({"id": r, "label": cfg["label"], "summary": cfg.get("summary", ""), "name": user["name"],
                      "user_id": user["id"], "title": user.get("title", ""), "next": step,
                      "href": step["href"] if step else ("/sign-in" if r == "customer" else home_path(r)),
                      "in_case1": r in CASE1_ROLES})
    return _page(request, "landing.html", title="Choose a role", cards=cards, landing=True,
                 examples=examples.with_status())


@app.get("/queue", response_class=HTMLResponse, include_in_schema=False)
def queue(request: Request):
    if (denied := _guard(request)):
        return denied
    wf = get_workflow()
    actor = actor_for(request)
    owned = wf.statuses_owned_by(actor.role)
    rows = [{**c, "status_label": wf.label(c["status"])} for c in store.list_claims(owned) if can_view(actor, c)]
    return _page(request, "queue.html", title="My tasks", claims=rows,
                 owned_statuses=[_status_view(wf, s) for s in owned])


@app.get("/claims", response_class=HTMLResponse, include_in_schema=False)
def claims_list(request: Request):
    if (denied := _guard(request)):
        return denied
    wf = get_workflow()
    actor = actor_for(request)
    rows = [{**c, "status_label": wf.label(c["status"])} for c in store.list_claims() if can_view(actor, c)]
    return _page(request, "claims.html", title="Claims", claims=rows)


@app.get("/remove-claims", response_class=HTMLResponse, include_in_schema=False)
def remove_claims(request: Request):
    """Demo housekeeping: pick practice claims to take off the lists."""
    if (denied := _guard(request)):
        return denied
    wf = get_workflow()
    rows = [{**c, "status_label": wf.label(c["status"])} for c in store.list_claims()]
    return _page(request, "remove_claims.html", title="Remove claims", claims=rows)


@app.get("/claims/{claim_id}", response_class=HTMLResponse, include_in_schema=False)
def workspace(claim_id: str, request: Request):
    if (denied := _guard(request)):
        return denied
    wf = get_workflow()
    actor = actor_for(request)
    if claim_id == "preview":
        claim = {"id": "preview", "claim_no": None, "status": "intimated", "stage": "Intake",
                 "claim_type": None, "owner": None, "risk_band": None, "preview": True}
        ctx = {"events": [], "ai_results": [], "actions": [], "current_ai": None}
    else:
        claim = store.get_claim(claim_id)
        if claim is None:
            return _page(request, "forbidden.html", status_code=404, title="Claim not found")
        if not can_view(actor, claim):
            return _page(request, "forbidden.html", status_code=403, title="Not available for this role")
        ctx = views.workspace(claim, actor) if claim.get("vehicle") else {
            "events": store.list_events(claim_id), "ai_results": store.list_ai_results(claim_id),
            "actions": [], "current_ai": None}
    current = wf.stage_index(claim["status"])
    stages = [{"name": s, "state": "done" if i < current else "current" if i == current else "todo"}
              for i, s in enumerate(wf.stages)]
    sla = claim.get("sla") or {}
    return _page(request, "workspace.html", title=claim.get("claim_no") or claim["id"], claim=claim,
                 status_label=wf.label(claim["status"]), sla=sla,
                 sla_hours=wf.status(claim["status"]).get("sla_hours"), stages=stages, tabs=TABS,
                 next_transitions=[_status_view(wf, s) for s in wf.allowed_targets(claim["status"], actor.role)],
                 example=examples.for_claim(claim), **ctx)


# --- customer ------------------------------------------------------------------------------------

@app.get("/sign-in", response_class=HTMLResponse, include_in_schema=False)
def sign_in_page(request: Request):
    """Customer sign-in (open from any role): name and mobile find the policy. ?as=<user id> pre-fills it
    for a practice customer."""
    from src.services import identity
    prefill = {}
    user = store.get_row("users", request.query_params.get("as") or "")
    if user and user.get("role") == "customer":
        policy = get_pas().find_policy(policy_no=user["linked"]["policy_no"])
        if policy:
            first, last = identity.split_name(policy["holder_name"])
            prefill = {"first_name": first, "last_name": last, "mobile": policy["mobile"]}
    return _page(request, "sign_in.html", title="Customer sign-in", prefill=prefill, signin=True, guide=None,
                 practice=examples.with_status())


@app.get("/report", response_class=HTMLResponse, include_in_schema=False)
def report(request: Request):
    if (denied := _guard(request)):
        return denied
    actor = actor_for(request)
    policy = get_pas().find_policy(policy_no=actor.linked["policy_no"])
    garages = [g for g in store.list_rows("garages") if g["network"]]
    garages.sort(key=lambda g: g["city"] != policy["city"])
    return _page(request, "report.html", title="Report a claim", policy=policy, garages=garages,
                 fnol_docs=intake.fnol_documents(),
                 example=examples.for_user(actor.user.get("id")))


@app.get("/my-claims", response_class=HTMLResponse, include_in_schema=False)
def my_claims_page(request: Request):
    if (denied := _guard(request)):
        return denied
    return _page(request, "my_claims.html", title="My claims", claims=customer.my_claims(actor_for(request)))


@app.get("/tracker", response_class=HTMLResponse, include_in_schema=False)
def tracker_page(request: Request, claim: str | None = None):
    if (denied := _guard(request)):
        return denied
    actor = actor_for(request)
    mine = customer.my_claims(actor)
    claim_id = claim or (mine[0]["id"] if mine else None)
    data = customer.tracker(actor, claim_id) if claim_id else None
    return _page(request, "tracker.html", title="Claim tracker", t=data, mine=mine)


# --- garage and finance --------------------------------------------------------------------------

@app.get("/jobs", response_class=HTMLResponse, include_in_schema=False)
def jobs(request: Request):
    if (denied := _guard(request)):
        return denied
    return _page(request, "jobs.html", title="Jobs", jobs=views.garage_jobs(actor_for(request)))


@app.get("/payments", response_class=HTMLResponse, include_in_schema=False)
def payments_page(request: Request):
    if (denied := _guard(request)):
        return denied
    rows = [{**p, "actions": views.payment_actions(p["claim_id"], p)}
            for p in payment.finance_queue() if p["claim_status"] == "payment_in_progress"]
    return _page(request, "payments.html", title="Payment queue", rows=rows, recon=False)


@app.get("/reconciliation", response_class=HTMLResponse, include_in_schema=False)
def reconciliation_page(request: Request):
    if (denied := _guard(request)):
        return denied
    bank = get_bank()
    rows = []
    for p in payment.finance_queue():
        if p.get("txn_ref"):
            rec = bank.get_payment(p["txn_ref"])
            rows.append({**p, "bank": rec, "actions": views.payment_actions(p["claim_id"], p)
                         if p["claim_status"] == "payment_in_progress" else []})
    return _page(request, "payments.html", title="Reconciliation", rows=rows, recon=True)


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
        messages=store.list_rows("channel_messages"),
        today=timeutil.today().isoformat(),
    )


@app.get("/page/{slug}", response_class=HTMLResponse, include_in_schema=False)
def placeholder(slug: str, request: Request):
    if (denied := _guard(request)):
        return denied
    item = next(i for i in get_workflow().roles[current_role(request)]["nav"] if i["path"] == request.url.path)
    return _page(request, "placeholder.html", title=item["label"])
