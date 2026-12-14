# Motor Claims POC

A proof-of-concept web app that takes an Indian motor insurance claim from first notice of loss (FNOL) to
payment and closure. It is built for a KPMG demo. Every external system is mocked, all data is synthetic,
and AI (Gemini) assists while a named human makes every decision that matters.

## Source of truth

`docs/BUILD_PLAN.md` is the full spec: scope, app layout, architecture, data model, claim statuses,
the end-to-end walkthrough, rules and sample values, demo scenarios and the case-by-case roadmap.
Read the sections a task touches before you change code. If the code and the plan disagree, stop and ask;
do not silently change either.

Milestone prompts live in `docs/prompts/`. Work on one milestone or case at a time.

## Stack

- Python 3.12, FastAPI + Uvicorn, REST under `/api`. Start with `python run.py`.
- Screens: server-rendered Jinja2 templates with plain JavaScript and CSS. No frontend framework, no build step.
- Store: SQLite. One JSON document per claim (`claims` table) plus an append-only `claim_events` table that
  feeds the audit trail and the timeline. Mock systems (PAS, CMS, IIB, bank) have their own tables.
- Files: local folder `storage/` (uploads and the database). Never committed.
- Config: YAML in `config/` (`flow.yaml` statuses, transitions, roles, SLAs; `rules.yaml` routing, fraud
  weights, depreciation, deductibles, limits, document checklists; `llm_providers.yaml` the AI model).
- AI: Gemini through the `google-genai` SDK, with images, video and PDFs as inputs. Key in `.env.local`
  as `GEMINI_API_KEY`. A `mock` provider returns canned answers for tests and offline demos.
- PDFs and images: PyMuPDF and Pillow.
- Tests: pytest, fully offline on the mock provider.

## Project layout

```
run.py                     start the server
config/                    flow.yaml, rules.yaml, llm_providers.yaml, settings.yaml
data/seed/                 synthetic policies, vehicles, garages, surveyors, IIB history, users, parts prices
data/samples/              sample photos and documents for demos and the AI test
storage/                   runtime database and uploads (gitignored)
src/api/                   FastAPI app and routers
src/core/                  config loading, env, store, workflow engine, rules engine
src/adapters/              mock PAS, CMS, IIB, bank, channels (one interface each)
src/ai/                    provider interface, Gemini and mock providers, the five AI tasks, prompts/
src/services/              claim logic per module (intake, evidence, triage, survey, assessment, adjudication, payment, closure)
src/ui/templates, static/  the shell, role pages, claim workspace
scripts/                   seed loader, Gemini check, AI test runner
tests/unit/                rules, workflow, adapters, AI schema tests
tests/cases/               one end-to-end test per build case (test_case_01_happy_path.py, ...)
docs/                      BUILD_PLAN.md and prompts/
```

## Commands

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt -r requirements-dev.txt
copy .env.example .env.local      # then put GEMINI_API_KEY in it (macOS/Linux: cp)
python scripts/seed.py            # reset the database and load seed data
python run.py                     # http://localhost:8000
python -m pytest -q               # offline, mock provider
python scripts/check_gemini.py    # one live Gemini call to check the key
```

## Rules for working in this repo

1. **Build case by case.** Case 1 (the happy path) first, then Cases 2 to 16 in order, as the roadmap in
   the plan says. Build only what the current case needs; do not build ahead.
2. **A case is done** when it runs end to end in the app, its test in `tests/cases/` drives the same path
   through the API on the mock provider, and every earlier case's test still passes.
3. **AI recommends, humans decide.** Every AI output is stored as an AIResult with its input references,
   output, confidence, reasons and model, and a person must accept or override it. AI never changes a
   claim's status by itself.
4. **No arithmetic or policy decisions by the model.** Depreciation, deductibles, routing, risk bands and
   authority limits are computed by the rules engine from `rules.yaml`. The model reads and explains them.
5. **Rules are data.** Thresholds, limits, SLAs and checklists live in YAML, never hard-coded.
6. **Every status change goes through the workflow engine**, which checks the transition and the actor's
   role and writes a `claim_events` row. No direct writes to a claim's status.
7. **Mocks behind adapters.** Services call adapter interfaces only, so a real system can replace a mock.
8. **AI calls go through `src/ai/tasks.py`** (`intake_chat`, `check_document`, `analyse_damage`,
   `score_risk`, `summarise_admissibility`), each with a fixed JSON output schema. Prompts live in
   `src/ai/prompts/`, not in code.
9. **Secrets:** never print, log or commit `.env.local` or the API key. Use synthetic data only; no real
   customer data.
10. **Ask first** before adding a dependency that is not in the stack above, or before changing the data
    model or status flow in a way the plan does not describe.

## Current status

Update this section at the end of every milestone or case.

- Milestone 0 (Foundation): **done** (14 Dec 2026). Config, store, seed data, workflow and rules engines,
  mock adapters (PAS, CMS, IIB, bank), AI layer (Gemini and mock providers, five tasks, draft prompts), the UI
  shell with role picker, per-role nav, workspace skeleton, dashboard placeholder and mock console; 132 unit
  tests passing offline.
- Next: Case 1 (the happy path), Milestone 1.

Decisions taken in Milestone 0 where the plan was unclear (approved with the M0 plan):
- Repair in progress → Assessed is made by claims ops once the invoice is matched to scope; "invoice
  received" is an event, not a status.
- A `system` actor may make only transitions marked `auto: true` in flow.yaml (e.g. intake skipped when the
  reporter's mobile matches PAS).
- A claim gets an internal id (`INT-xxxxxxxx`) at Intimated; `claim_no` (MC-YYYY-NNNNNN) is set at
  Registration by mock CMS.
- Data-model additions: vehicle `engine_cc`, `registration_date`, `body_type`; tables `cms_claims`,
  `parts_catalogue`, `ai_results`, `mock_settings`.
- OD up to ₹50,000 with high risk routes to on-site survey plus SIU. Hard stops recommend rejection.
  Rejection needs a reason and a rule.
- Nav is per role (from the plan's Screens by role table); the customer has no internal claims list.
- Authority levels (handler, senior handler, manager, committee) are claims-ops users, not extra roles.
- Seed dates are offsets from the seed run date, so run `python scripts/seed.py` before a demo.

Open after Milestone 0:
- `scripts/check_gemini.py` has not been run live: it needs `GEMINI_API_KEY` and `GEMINI_MODEL` in `.env.local`.
  The five output schemas convert cleanly with the google-genai SDK offline.
- Claim search box and notifications bell are inert; dashboard is a placeholder (Milestone 6).
- Large videos (over about 20 MB) will need the Gemini Files API; inline parts only for now.
- The 20 historical claims for the dashboard and sample photos/documents are not seeded yet.
- Status SLA hours are set only where the plan gives a basis (In review, In adjudication, Payment in
  progress, Reopened).
