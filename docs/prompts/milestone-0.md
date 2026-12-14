Read CLAUDE.md, then these sections of docs/BUILD_PLAN.md: Overview, App layout, Architecture (including
Tech stack), Data model, Claim status flow, and Rules and sample values.

Your task is Milestone 0 (Foundation). Build the skeleton that every later case extends. Do not build
any claim journey yet; Case 1 comes next, in a separate session.

Build these:

1. Project setup
   - requirements.txt (fastapi, uvicorn[standard], jinja2, python-multipart, pyyaml, google-genai,
     pymupdf, pillow, python-dotenv) and requirements-dev.txt (pytest, httpx).
   - run.py, .env.example (GEMINI_API_KEY=, GEMINI_MODEL=), .gitignore (.env.local, storage/, .venv/,
     __pycache__/), and a short README.md with the run commands from CLAUDE.md.
   - git init with a first commit at the end.

2. Config (config/*.yaml), filled with the values in the plan
   - flow.yaml: the 15 main statuses and 2 side statuses, the allowed transitions, the role allowed to
     make each one, and SLA hours; the 8 roles; the 10 stages for the stage tracker.
   - rules.yaml: routing rules, fraud signals and weights, risk bands and hard stops, parts depreciation,
     IDV depreciation, standard deductibles, total-loss threshold, NCB slabs, authority limits, SLAs, and
     the mandatory documents per claim type.
   - llm_providers.yaml: active_provider (gemini or mock), the Gemini model read from GEMINI_MODEL,
     temperature, and max tokens. Do not hard-code a model name from memory: if GEMINI_MODEL is empty,
     the Gemini provider stops with a clear message asking for it.

3. Store (src/core/store.py)
   - SQLite in storage/claims.db: a claims table (one JSON document per claim) and an append-only
     claim_events table (claim_id, at, kind, from_status, to_status, actor_role, actor_name, detail).
   - Tables for the mock systems: policies, vehicles, garages, surveyors, iib_history, payments_bank, users.

4. Seed data (data/seed/*.json and scripts/seed.py)
   - Synthetic, Indian and plausible: about 25 private-car policies with vehicles (hatchbacks, sedans,
     SUVs), owners with mobiles, IDV, NCB, add-ons, some with financiers; IIB history for 8 vehicles,
     2 with repeat claims; 6 panel surveyors in Mumbai, Delhi, Bengaluru, Pune and Hyderabad, one with
     an expired licence; 5 network garages and 1 non-network garage with labour rates from Rs 600 to
     Rs 1,200 per hour; about 60 parts with prices; one demo user per role with the authority limits.
   - scripts/seed.py drops and reloads everything.

5. Workflow engine (src/core/workflow.py)
   - Loads flow.yaml. One function moves a claim to a new status: it checks the transition is allowed
     and the actor's role may make it, updates the claim, and writes a claim_events row. Anything else
     raises a clear error.

6. Rules engine (src/core/rules.py)
   - Loads rules.yaml. Functions for: parts depreciation by part type and vehicle age, standard
     deductible by engine cc, total-loss check, risk score and band from signals, route for a claim,
     authority level for an amount, mandatory documents for a claim type. Pure functions, no AI.

7. Mock adapters (src/adapters/)
   - pas.py: find a policy by vehicle number, mobile or policy number; update NCB.
   - cms.py: create a claim record and return a claim number (format MC-2026-000001).
   - iib.py: claim history for a vehicle.
   - bank.py: pay a payee and return a transaction reference; outcome settles by default and can be
     forced to pending, failed or returned from the mock console.
   - One interface per adapter so a real system could replace it.

8. AI layer (src/ai/)
   - provider.py: a provider interface with a Gemini provider (google-genai, key from GEMINI_API_KEY in
     .env.local, model from config, accepts text plus image, video and PDF parts, asks for JSON that
     matches a schema) and a mock provider that returns canned JSON.
   - tasks.py: intake_chat, check_document, analyse_damage, score_risk (explains the rules engine's
     score; it does not compute it), summarise_admissibility. Each has a fixed input and output schema,
     stores an AIResult row, and returns the result. For Milestone 0 they only need to work end to end
     on the mock provider; prompts can be first drafts in src/ai/prompts/.
   - scripts/check_gemini.py: one live call that prints the model name and a short reply. It must never
     print the key.

9. UI shell (src/ui/)
   - base.html: header with app name, claim search box (can be inert for now), role picker for the 8
     roles with no password, and a left nav that changes with the role.
   - Pages, mostly empty for now: My work queue, Claims list, a claim workspace skeleton (top bar, the
     10-stage tracker, the tabs from the plan, an empty AI panel and action bar), a Dashboard placeholder,
     and a Mock systems console that lists the seeded policies, garages, surveyors, IIB history and bank
     payments.

10. Tests (tests/unit/)
    - Workflow: allowed and refused transitions, wrong role refused, event written.
    - Rules: depreciation, deductible, total loss, risk bands, routing and authority levels against the
      plan's values.
    - Adapters and AI tasks on the mock provider (schema of each output).

Done when:
- `python scripts/seed.py` then `python run.py` serves the app at http://localhost:8000.
- The role picker switches roles and the left nav changes; the mock console shows the seed data.
- `python -m pytest -q` passes offline.
- With a key in .env.local, `python scripts/check_gemini.py` prints a reply.
- CLAUDE.md "Current status" says Milestone 0 is done and lists anything left open.

Work this way: first give me a plan (files to create, the main data structures, and anything in the
plan that is unclear or contradictory) and wait for my approval. Then build in small steps, run the tests
as you go, and finish with a short summary of what was built and how to run it.
