# Motor Claims POC

A proof-of-concept web app for Indian motor insurance claims, from first notice of loss to payment and
closure. Every external system is mocked and all data is synthetic. The spec is `docs/BUILD_PLAN.md`;
working rules are in `CLAUDE.md`.

## Run it

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt -r requirements-dev.txt
copy .env.example .env.local      # then put GEMINI_API_KEY and GEMINI_MODEL in it (macOS/Linux: cp)
python run.py                     # http://localhost:8000 (seeds the database on first start)
python scripts/seed.py            # only to reset: deletes every claim and reloads the seed data
python -m pytest -q               # offline, mock provider
python scripts/check_gemini.py    # one live Gemini call to check the key
```

Customers sign in with first name, last name and mobile; the policy is found for them. The landing page at `/`
lets you pick who to act as and lists five **practice claims** (Case 1, own damage up
to ₹50,000): different customers, cars and accidents, each with its own depreciation, deductible and shares.
Pick a role in the header to see that role's screens. Claims operations sees **Mock systems** (seeded PAS
policies, CMS, IIB, bank payments, garages, surveyors) and **Rules & config**.

To run without Gemini, set `LLM_PROVIDER=mock` in `.env.local`; the AI tasks then return canned answers.
