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
- Case 1 (the happy path): **done** (14 Dec 2026). FNOL chat with photo upload and a confirmed summary, auto
  verification against PAS, registration (CMS number, duplicates, in-force check), evidence with AI document
  checks and a DL validity rule, the garage's itemised estimate, triage (rules score and route, AI explains),
  digital review (AI parts list, ops accepts or corrects), Gate 1 scope with depreciation, 18% GST and deductible,
  repair and invoice match, Gate 2 within the handler's authority, maker-checker payment through the mock bank,
  reconciliation, closure (settlement notice, CMS closed, NCB reset). Screens: customer report/my claims/tracker,
  garage jobs, finance payment queue and reconciliation, the claim workspace tabs and action bar. 204 tests
  passing offline, including `tests/cases/test_case_01_happy_path.py` (it also renders every role's screens at
  every stage).
- Next: Case 2.

Decisions taken in Case 1 (approved with the Case 1 plan):
- The garage submits its itemised estimate during Evidence (the checklist's "estimate" item); triage routes on it.
- Checklist items say how they are satisfied (`satisfied_by` in rules.yaml: FNOL, PAS, DL upload, garage estimate);
  repair bills are required only at assessment. Who uploads what, and when, is `document_uploads` in rules.yaml.
- GST 18% (`assessment.gst_rate`, a sample value) on parts and labour; depreciation and GST on it are the
  customer's share, with the deductible.
- Mock AI answers can vary by input (`mock_outputs/<task>/<variant>.json`) and carry date placeholders, so canned
  dates stay current. Every AI call is told the current IST date and time.
- Payments have their own small flow (`payment_flow` in flow.yaml: prepared → verified → authorised → issued →
  bank outcome); a claim moves to Settled when all its payments are reconciled. Who may decide which AI task is
  `ai_decision_roles` in flow.yaml. Damage analysis and the intake chat are decided through their own screens.
- SLA due times are stamped on the claim at every status change. New mock table `channel_messages` (mock
  WhatsApp/SMS/email), shown on the mock console and the customer tracker.
- Synthetic policy wording clauses (`config/policy_wording.yaml`) feed the admissibility summary.
- `scripts/make_samples.py` draws SPECIMEN RC and DL images into `data/samples/case01/`.

After Case 1, before Case 2 (14 Dec 2026):
- Damage analysis sends the catalogue's part names to Gemini (`catalogue_parts`) and the prompt asks it to use
  them, so its parts list maps onto catalogue lines without manual picking.
- Gemini media: up to `inline_limit_mb` in total goes inline; above that every photo and video is uploaded through
  the Files API, waited on until processed, and deleted after the call. Upload limit per file is now 100 MB.
- `LLM_PROVIDER` (mock or gemini) lives in `.env.local`; `.env.example` documents all three settings. The
  config default is gemini, so without a key set `LLM_PROVIDER=mock`.
- UI restyle: navy frame, a colour per role, AI shown in violet; landing page at `/` to pick who to act as; a
  "Next step" guide on every page names the person who acts next and switches to them.
- `python run.py` seeds the database only when it has no data; `scripts/seed.py` is for deliberate resets.
- Five Case 1 practice claims (`data/samples/examples.yaml`): Rohan plus four new customer users (U-CUST-02..05,
  Mumbai-area policies, all repaired at Speedline Motors). A role can now have several demo people: a `user`
  cookie picks one (person picker in the top bar), the guide switches to the claim's own customer. The mock
  provider picks canned answers per vehicle (`mock_outputs/examples/<vehicle key>/`), falling back to the
  shared ones. `tests/cases/test_case_01_examples.py` drives each example to Closed and checks its shares.
- The "My work queue" nav item is labelled "My tasks" (user request; same page, /queue).
- FNOL order changed at the user's request (BUILD_PLAN walkthrough stages 1, 3, 4 updated; statuses unchanged):
  the customer signs in with first name, last name and mobile (`/sign-in`, `src/services/identity.py`; any
  PAS policyholder, a user row is created on first sign-in; only the 5 practice customers get car-specific mock
  AI answers). The policy and vehicle come from the sign-in. RC, DL and damage media are uploaded with the report
  (`/api/fnol/documents`; the list comes from rules.yaml) and required to submit; AI checks run when the claim
  opens. Claims ops accepts or overrides each check, and Register is refused until every customer document has
  passed and been decided. The garage sees the claim (Jobs) only after registration
  (`garage_jobs_exclude_statuses` in flow.yaml); Evidence pending now waits mainly for the garage estimate.
  Customers may replace a document at Registered or Evidence pending; for RC and DL the newest file counts.
- Claims ops sidebar "Remove claims" (demo housekeeping): takes a practice claim off every list (queues, Claims,
  Jobs, My claims, guide, registration duplicate check, finance lists) by marking the claim doc `removed` and
  adding a `removed_from_lists` event. Nothing is deleted; the append-only audit trail is untouched.
- Fewer clicks for claims ops (user request; `src/services/shortcuts.py`, statuses and transitions unchanged): combined
  buttons accept the AI result in the person's name and take the decision in one click (accept all documents and
  register; send to triage; accept the risk explanation and route; accept the parts list and approve the scope when it
  matches the estimate; match the invoice and send to adjudication; accept the summary and approve within authority).
  After a person's action, the next AI or system step runs on its own (triage, damage analysis, admissibility summary,
  preparing the payment); it never moves the status. If it fails, an `auto_step_skipped` event is written and the
  old single-step button comes back. The Documents tab has "Accept all passing checks"; failing checks stay one by
  one. The single-step endpoints are kept. Case 1 needs 7 claims-ops clicks instead of 19
  (`tests/cases/test_case_01_shortcuts.py`).

Open after Case 1:
- Live Gemini still not run (no key). The Gemini AI test waits for KPMG to confirm sample images may be sent.
- Damage photos and a short walkaround video (up to 100 MB) for the demo are to be supplied by the user.
- Fraud signals not computed yet: those needing data later cases bring (see the note in rules.yaml).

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
- Media over `inline_limit_mb` (llm_providers.yaml) now goes through the Gemini Files API (added after Case 1;
  not yet run live).
- The 20 historical claims for the dashboard and sample photos/documents are not seeded yet.
- Status SLA hours are set only where the plan gives a basis (In review, In adjudication, Payment in
  progress, Reopened).
