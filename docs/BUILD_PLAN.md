# Motor claims POC - build plan and blueprint

Exported 14 Dec 2026. This file is the build spec; CLAUDE.md points here.

## Overview

We will build one web app that takes an Indian motor insurance claim from first notice of loss (FNOL) to payment and closure. It is a POC: every external system is mocked, all data is synthetic, and AI assists while a named human makes every decision that matters.

**In scope**

- The 10-stage parent workflow and its three loops: missing evidence, re-survey and dispute.
- The three child maps in full: surveyor management, loss assessment and claim payment.
- All six claim types: OD (own damage), theft, total loss, TP (third party), PA (personal accident) and add-on. Add-on covers such as zero depreciation or consumables are handled as lines inside an OD claim, not as a separate flow.
- Eight actor roles in one app, switched by a demo role picker.
- Five AI assists behind one swappable AI layer: intake chat, document check, damage vision, risk score and adjudication summary.
- A rules engine for referrals, deductions, depreciation, approval limits and SLAs.
- A full audit trail on every claim.

**Out of scope for the POC**

- Real PAS, CMS, CRM, IIB, bank or WhatsApp integrations. These are mocked behind adapters so they can be swapped in later.
- Separate mobile apps, real authentication and SSO, and production hosting.
- Roadside assistance as a claim, and a stolen car being recovered before the theft claim is settled.

**Design principles**

1. **One claim, one timeline.** Every action, document, AI output and decision is an event on the claim.
2. **AI recommends, humans decide.** Every AI output shows its confidence and reasoning, and must be accepted or overridden by a person.
3. **Rules are data, not code.** Limits, SLAs and deduction tables live in config files that can be edited without a redeploy.
4. **Mocks behind adapters.** Each external system has an interface, so a real integration replaces only the adapter.

## App layout

The app is one web application with a shared shell. A role picker in the header switches between the eight actors, so the whole claim can be demoed end to end from one browser.

**Shell, the same on every screen**

- **Header:** app name, global claim search by claim ID, policy number, vehicle number or mobile, the role picker, and a notifications bell for SLA breaches and items assigned to me.
- **Left nav:** changes with the role. Every role gets **My work queue**, **Claims** and **Dashboard**. Ops also gets **Rules & config** and **Mock systems**.
- **Main area:** a list or a claim workspace.

**The claim workspace**

One page per claim, used by every internal role:

1. **Top bar:** claim ID, claim type, status chip, SLA timer, assigned owner and risk badge.
2. **Stage tracker:** the 10 stages as a horizontal stepper, with loop-backs shown when they happen.
3. **Tabs:**
   1. Summary
   2. Policy & coverage
   3. Documents
   4. Survey
   5. Assessment & repair
   6. Investigation (SIU and legal)
   7. Adjudication
   8. Payments
   9. Timeline & audit
4. **AI panel** on the right: the AI output for the current stage, with confidence, reasons and Accept or Override buttons.
5. **Action bar:** only the actions allowed for this role in this status.

**Screens by role**

| Role | Main screens | Key actions |
| --- | --- | --- |
| Customer / claimant | Report a claim (chat), My claims, Upload evidence, Claim tracker | Report loss, answer questions, upload RC, DL, FIR and photos, raise a grievance |
| Customer service | Intake queue, Intake form, Claim summary | Verify reporter and driver, record incident details, send settlement notices |
| Claims operations | Work queue, Claim workspace, Survey assignment, Assessment, Adjudication, Closure | Register, triage, route, appoint surveyor, authorise scope, decide, close, reopen |
| Surveyor / loss assessor | My inspections, Inspection form, Report builder | Accept and schedule, record findings and photos, submit the survey report |
| Partner garage | Jobs, Estimate builder, Repair progress, Invoice | Submit estimate, log supplements for hidden damage, submit final invoice |
| Investigator / SIU | Referrals queue, Investigation workspace | Record findings, clear or confirm fraud |
| Legal team | Liability queue, Liability review | Record the liability decision on TP claims |
| Finance | Payment queue, Payment workspace, Reconciliation | Verify, authorise within limits, issue, reconcile, resolve exceptions |

**Two extra screens for the demo**

- **Mock systems console:** shows the mock PAS, CMS, IIB and bank records, and lets the presenter force outcomes such as a failed payment or an IIB hit.
- **Dashboard:** claims by stage and type, SLA breaches, fraud referrals and average cycle time.

## Architecture

The app has five layers. The two highlighted boxes, the AI service layer and the AI provider adapter, are where Gemini plugs in; a mock provider stands in for tests and offline demos.

```
Web app (one shell, eight roles: role picker, queues, claim workspace, FNOL chat, dashboard, mock console)
        |
API layer (REST, role and status checks on every action)
        |
Core services: Workflow engine | Rules engine | Claim modules
               AI service layer | Audit and timeline | SLAs and notifications
        |
Adapters (mocked, swappable): Mock PAS/CMS | Mock IIB | Mock bank | Mock channels | Gemini (mock for tests)
        |
Database and file store (SQLite + local folder): claims, mock system tables, rules config, documents, audit log
```

Core services read and write the database directly. Each mock keeps its records in the same database, so the presenter can inspect and change them from the mock systems console.

**How the AI layer stays provider-neutral**

- Each AI task is one function with a fixed input and output schema: `intakeChat`, `checkDocument`, `analyseDamage`, `scoreRisk` and `summariseAdmissibility`.
- Prompts and policy wording live in versioned files, not in code.
- Every call saves its input references, output, confidence and the model used to the AIResult table.
- A switch in config runs any task on canned sample outputs, so the demo still works offline or if the provider is down.

**Tech stack**

The stack follows the team's [agentic-los](https://github.com/shireesh-git/agentic-los) repo, used only as a reference for the stack; no code, data or cloud resources are shared. The POC is built and run on a local machine for now.

| Layer | Choice | Pattern taken from agentic-los |
| --- | --- | --- |
| Language | Python 3.12 | Same |
| Web and API | FastAPI with Uvicorn; REST under `/api`; started with `python run.py` | Same |
| Screens | Server-rendered Jinja2 pages with plain JavaScript and CSS, no frontend framework; one shell with a role picker and no passwords | Same as its LOS screen (`flow.html`, `flow.js`) |
| Claim store | SQLite: one JSON document per claim, plus an append-only event table that feeds the audit trail and timeline | Same as its `flow_cases` and `flow_events` tables |
| Files | Local storage folder | Same |
| Configuration | YAML files for statuses, roles, gates and SLAs (`flow.yaml`), rules and limits (`rules.yaml`) and the AI model (`llm_providers.yaml`) | Same files and roles |
| AI | Gemini through Google's `google-genai` SDK, with vision for photos, video and documents; the project's own Gemini API key, kept in a local env file and never committed; a `mock` provider for offline runs and tests | Same provider setup |
| PDFs and images | PyMuPDF and Pillow | Same |
| Tests | pytest, fully offline on the mock provider | Same |
| Run and deploy | Local run for now; Docker and Cloud Run can be added later | Same |

**Not carried over:** ADK agents on Agent Runtime, BigQuery, the knowledge graph, and the OpenAI and NVIDIA providers. The claim steps are short and rule-driven, so plain Gemini calls are enough for the POC; ADK can be added later if a step needs an agent.

## Data model

The model has 18 entities. **Claim** is the hub: every other record hangs off it, and every change writes a **ClaimEvent** to the timeline. The mock PAS, CMS and IIB data sits in the same database under separate tables.

| Entity | Purpose | Key fields |
| --- | --- | --- |
| Policy *(mock PAS)* | Cover held by the customer | policy\_no, vehicle\_no, holder, mobile, start and end dates, IDV, NCB %, add-ons (zero-dep, RTI, engine protect, consumables), PA cover, standard and voluntary deductible |
| Vehicle | Insured vehicle | reg\_no, make, model, variant, year, fuel, chassis\_no, engine\_no, financier |
| Party | Any person on a claim | role (insured, driver, reporter, third party, injured), name, mobile, DL number and validity |
| Claim | The hub record | claim\_no, policy\_id, claim\_type, sub\_type (cashless or reimbursement), loss\_datetime, intimation\_datetime, location, description, channel, status, stage, risk\_score, risk\_band, owner, SLA due dates |
| ClaimEvent | Timeline and audit | claim\_id, actor\_role, actor\_name, action, from\_status, to\_status, payload, timestamp |
| Document | Evidence files | claim\_id, doc\_type (RC, DL, FIR, photo, video, estimate, invoice, NTC, RTO letter, medical), file, uploaded\_by, AI quality result, verified flag |
| AIResult | Every AI output | claim\_id, stage, kind (intake, doc check, damage, risk, adjudication), input refs, output JSON, confidence, reasons, accepted or overridden, by whom |
| FraudCheck | Triage signals | claim\_id, rule\_id, signal, weight, source (IIB, rule, ML) |
| Referral | Routing decision | claim\_id, route (digital, survey, SIU, legal, specialist), reason, status |
| Surveyor | Panel surveyor | name, licence\_no, licence expiry, regions, vehicle classes, active load, rating |
| SurveyAssignment | Surveyor child map | claim\_id, surveyor\_id, inspection\_type (on-site, video, self), scope, evidence required, due date, scheduled\_at, status |
| SurveyReport | Surveyor output | assignment\_id, findings, cause, damaged parts, loss estimate, photos, recommendation, version |
| Garage | Partner workshop | name, network flag, city, labour rate per hour, GST no |
| Estimate | Garage estimate and supplements | claim\_id, garage\_id, type (initial or supplement), lines (part, labour, paint, qty, rate, tax), total, status |
| Assessment | Loss assessment | claim\_id, loss\_class (repair, total loss, theft), approved lines, depreciation, deductible, salvage, insurer share, customer share, assessed net |
| Decision | Adjudication outcome | claim\_id, outcome (approve, partial, reject), amount, reasons, rules applied, handler, authority level |
| Payment | Each payout | claim\_id, payee type (garage, claimant, injured, financier), amount, bank details, approval chain, txn\_ref, status (prepared, verified, authorised, issued, settled, failed, returned), reconciled flag |
| Grievance | Disputes and reopenings | claim\_id, raised\_by, reason, route (reconsideration or re-survey), outcome |

**Two config tables, not claim data**

- **RuleSet:** versioned JSON for referral rules, deductions, depreciation, limits and SLAs.
- **User:** demo users per role, with their delegated authority limit in rupees.

## Claim status flow

A claim moves through 15 main statuses, plus two side statuses. A small workflow engine allows only the transitions below, checks the role making each one, and writes every move to ClaimEvent. Review routes run in parallel, and the claim leaves review only when every route it was sent to has finished.

| # | Status | Owner | Moves to | Trigger |
| --- | --- | --- | --- | --- |
| 1 | Intimated | Customer service | Registered | Reporter and driver verified, incident recorded |
| 2 | Registered | Claims ops | Evidence pending | Policy found in PAS, claim created in CMS, SLA clock starts |
| 3 | Evidence pending | Customer | Under triage | Every mandatory document for the claim type passes the AI check |
| 4 | Under triage | Claims ops | In review, Evidence pending, Rejected | Cover check, fraud signals and classification. Gaps go back to step 3 |
| 5 | In review | Survey, SIU, legal | In assessment, Rejected | All routes complete. A confirmed fraud goes to Rejected |
| 6 | In assessment | Claims ops, garage | Scope approved, Awaiting NTC, Assessed | Estimate reviewed and loss classified. Total loss goes straight to Assessed after IDV valuation |
| 7 | Scope approved | Garage | Repair in progress | Gate 1: insurer and customer shares agreed. For reimbursement at a non-network garage, the customer acts for the garage |
| 8 | Repair in progress | Garage | Supplement review, Invoice received | Hidden damage pauses the work; otherwise repairs complete |
| 9 | Supplement review | Surveyor, claims ops | Scope approved, In review (re-survey) | Revised estimate approved, or a reinspection is needed |
| 10 | Awaiting NTC | Customer | Assessed | Theft only: non-traceable certificate and RTO letter uploaded, then IDV valuation done |
| 11 | Assessed | Claims ops | In adjudication | Invoice matched to scope, or IDV valuation done |
| 12 | In adjudication | Claims ops handler | Payment in progress, Rejected, In review (re-survey) | Gate 2: handler decides within their authority limit |
| 13 | Payment in progress | Finance | Settled | Every payment on the claim settled and reconciled |
| 14 | Settled | Customer service, claims ops | Closed | Settlement notice sent, CMS and PAS updated |
| 15 | Closed | None | Reopened | Customer raises a grievance within 30 days |

**Side statuses**

- **Rejected:** reachable from triage, review or adjudication. It always records the reason and the rule applied, then moves to Closed.
- **Reopened:** a grievance or contested settlement. It goes back to In adjudication for human reconsideration, or to In review when a new survey is needed.

**Sub-statuses inside a stage**

- **Survey:** requested → appointed → accepted → scheduled → inspected → report submitted → report accepted, or clarification requested.
- **SIU:** open → cleared or fraud confirmed.
- **Legal:** open → liability accepted, apportioned or denied.
- **Payment:** prepared → verified → authorised → issued → settled, or failed or returned → exception → re-verified.

## End-to-end walkthrough

Each stage below is one screen flow in the app. The AI column shows what the AI layer suggests; the rules column shows what the rules engine enforces. Every AI output needs a person to accept or override it.

| Stage | Who acts | What the app does | AI assist | Rules applied |
| --- | --- | --- | --- | --- |
| 1. FNOL | Customer | The customer signs in with first name, last name and mobile; the policy is found in mock PAS and picked automatically. Chat widget asks what happened, when, where, who was driving, injuries and third parties. Accepts photos in the chat. The customer uploads the mandatory documents (RC, DL, damage photos or video) with the report and cannot submit without them. Channel is tagged as app, WhatsApp, call or email (all simulated) | Conversational intake in English or Hindi; extracts structured fields and suggests a claim type | Intimation over 24 hours after loss raises a late-intimation flag |
| 2. Intake | Customer service | Pre-filled intake form from the chat. Verify reporter and driver against the mock PAS and the DL | Summary of the chat for the agent | DL must be valid on the loss date |
| 3. Registration | Claims ops | Verify the customer's documents (accept or override each AI check), then look up the policy by vehicle, mobile or policy number in mock PAS. Create the claim in mock CMS, assign the claim number and start the SLA clock. The garage is brought in after this | Document check results from FNOL | Every customer document passed and decided before registration; policy must exist; duplicate check on vehicle and loss date |
| 4. Evidence | Garage, customer | Checklist of documents for this claim type, mostly complete from FNOL. The garage submits its estimate; the customer replaces any document claims ops did not accept. Upload screen shows pass, fail or missing per document | Document check: right type, readable, fields match the policy (reg no, name), photo quality | Mandatory list by claim type (see Rules). Missing items trigger a request back to the customer |
| 5. Triage | Claims ops | Cover check, fraud panel with every signal and its weight, claim type confirmation, route picker | Risk score 0 to 100 with reasons | Loss date inside policy period; exclusions; referral rules decide SIU and legal |
| 6. Review | Surveyor, garage, SIU, legal | One or more routes run in parallel. Survey follows the surveyor child map (below) | Damage vision on photos and video: parts, severity, repair or replace | Surveyor eligibility: licence valid, region, vehicle class, load |
| 7. Loss assessment | Claims ops, garage, surveyor | Follows the loss assessment child map (below) | Compares the vision findings and the survey with the estimate line by line and flags mismatches | Depreciation, deductibles, add-ons, labour rates, salvage |
| 8. Adjudication | Claims ops handler | Decision screen: assessed amount, deductions breakdown, evidence links, approve, partial or reject | Policy-grounded summary of admissibility, citing policy clauses | Handler can approve only within their authority limit; above it, escalates |
| 9. Payment | Finance | Follows the payment child map (below). One claim can have several payments | None | Maker-checker; duplicate payment check; authority limits |
| 10. Closure | Claims ops, customer service | Settlement notice, CMS closed, PAS NCB reset, audit view. Grievance button for the customer | Closure summary | NCB lost on an OD claim; grievance window 30 days |

**Child map: surveyor management**

1. Ops records why a survey is needed, the inspection type (on-site, video or self-inspection), the scope and the evidence required.
2. The app suggests eligible panel surveyors ranked by region, load and rating. Ops appoints one and the brief is sent with a due date.
3. The surveyor accepts and schedules a time and place.
4. The customer or garage confirms the vehicle is available and uploads documents, photos and the garage estimate.
5. The surveyor inspects and records findings with photos. Damage vision pre-fills the damaged parts list for the surveyor to correct.
6. The surveyor assesses cause and extent against the evidence and policy terms.
7. The surveyor submits the report with findings, loss estimate and evidence.
8. Ops checks the report for completeness and accepts it, or asks for clarification or reinspection, which sends it back to step 5.

**Child map: loss assessment**

1. Ops receives the assessment pack: survey report, policy and any SIU or legal findings.
2. The garage submits an itemised estimate: parts, labour, paint and GST.
3. Ops reviews the estimate against the survey and cover, resolves differences with the garage, and classifies the loss as repair, total loss or theft.
4. **Repair path:**
   1. Ops authorises the repair scope and the app shows the insurer share and customer share (Gate 1).
   2. The garage repairs. If it finds hidden damage, it pauses that work and submits a supplement with photos.
   3. The surveyor reviews the supplement and reinspects if needed; ops approves it.
   4. The garage submits the final invoice, job card and completion photos.
5. **Total loss or theft path:** verify IDV, records and salvage. Theft waits for the NTC and RTO letter.
6. Ops matches the invoice to the approved scope, applies policy terms and sends the assessed loss to adjudication.

**Child map: claim payment**

1. Ops prepares the payment request: approved net amount, payee and supporting documents.
2. Finance verifies entitlement, payee and bank details, the amount and duplicates.
3. Finance authorises within delegated limits; above the limit it goes to a second approver.
4. Finance issues the payment and the mock bank returns a transaction reference.
5. The mock bank settles it, leaves it pending, or fails or returns it. Failures go to the exceptions queue, are corrected and re-verified, then retried from step 2.
6. Settled payments are reconciled against the bank confirmation and posted to the ledger.
7. Customer service sends the settlement notice with the payment reference.
8. Ops closes the claim once every payment on it has settled.

## Rules and sample values

The regulatory values below were checked on 14 Dec 2026 against IRDAI's 2024 master circulars and insurers' published rules, and are marked as verified. Everything else, such as routing thresholds, fraud weights and authority limits, is a realistic sample for the POC. All values live in editable config files.

**Routing rules**

| Condition | Route |
| --- | --- |
| OD, estimate up to ₹50,000, low risk | Digital review (video or self-inspection) |
| OD over ₹50,000, or medium risk | On-site survey |
| Estimate over 75% of IDV | On-site survey, then the total-loss path |
| Theft | SIU, plus wait for NTC and RTO letter |
| Third-party injury or property | Legal review |
| PA claim | Specialist review of medical documents |
| High risk on any claim | SIU, in parallel with the other routes |

The ₹50,000 digital-review threshold follows IRDAI: under the 2024 policyholder protection master circular, motor losses below ₹50,000 do not have to be surveyed by a registered surveyor ([Upstox](https://upstox.com/news/personal-finance/insurance/car-insurance-survey-not-required-for-loss-below-50-000-says-finance-ministry-check-irdai-rules-here/article-186369)).

**Fraud signals and risk bands**

| Signal | Weight |
| --- | --- |
| Same photo found on another claim (image hash) | +40 |
| Photo date before policy start, or photo location far from the stated location | +30 |
| Loss within 30 days of policy start | +25 |
| Intimation more than 7 days after loss | +25 |
| Mock IIB: 2 or more claims on the vehicle in 12 months | +20 |
| Estimate over 60% of IDV | +15 |
| Theft claim with only one key submitted | +15 |
| Intimation 1 to 7 days after loss | +10 |
| Night-time single-vehicle accident | +10 |

Bands: 0 to 30 is low, 31 to 60 is medium, above 60 is high. Hard stops go to SIU or rejection whatever the score: invalid DL, policy not in force on the loss date, or a driver under the influence per the FIR.

**Depreciation on parts** (verified; waived if the policy has zero-depreciation cover)

| Part | Depreciation |
| --- | --- |
| Rubber, nylon, plastic, tyres, tubes, batteries, airbags | 50% |
| Fibreglass | 30% |
| Glass | 0% |
| Paint material (not paint labour) | 50% |
| Labour | 0% |
| Metal parts, vehicle up to 6 months old | 0% |
| Metal parts, 6 months to 1 year | 5% |
| Metal parts, 1 to 2 years | 10% |
| Metal parts, 2 to 3 years | 15% |
| Metal parts, 3 to 4 years | 25% |
| Metal parts, 4 to 5 years | 35% |
| Metal parts, 5 to 10 years | 40% |
| Metal parts, over 10 years | 50% |

**Deductibles, valuation and NCB**

- **Standard deductible (formerly compulsory):** ₹1,000 for private cars up to 1,500 cc, ₹2,000 above 1,500 cc. Any voluntary deductible comes from the policy.
- **Total loss:** declared when repair cost exceeds 75% of IDV. Payout is IDV minus deductibles minus salvage value if the customer keeps the wreck, or IDV minus deductibles if the insurer takes it.
- **Return-to-invoice add-on:** on total loss or theft, pays the invoice price instead of IDV.
- **NCB slabs:** 20%, 25%, 35%, 45% and 50%. An OD claim resets NCB to 0% at renewal.
- **Add-ons modelled:** zero depreciation, return to invoice, engine protect, consumables and roadside assistance.

**IDV depreciation by vehicle age** (verified): 5% up to 6 months, 15% up to 1 year, 20% up to 2 years, 30% up to 3 years, 40% up to 4 years and 50% up to 5 years. Beyond 5 years, IDV is agreed between insurer and customer. This schedule sets the IDV on the policy; it is separate from the parts schedule above.

The standard deductibles of ₹1,000 and ₹2,000 and the 75%-of-IDV total-loss rule are also verified ([Zurich Kotak](https://www.zurichkotak.com/knowledge-center/car-insurance/irdai-rules-for-car-insurance-plans), [Tata AIG](https://www.tataaig.com/knowledge-center/car-insurance/what-is-car-depreciation-rate-in-india)).

**Authority limits**

| Role | Can approve up to |
| --- | --- |
| Claims handler | ₹50,000 |
| Senior handler | ₹2,00,000 |
| Claims manager | ₹10,00,000 |
| Claims committee | Above ₹10,00,000 |
| Finance checker | ₹5,00,000 per payment; above that needs a second approver |

**SLAs**

| Step | Target | Basis |
| --- | --- | --- |
| Customer intimates the claim | Within 24 hours of loss | Insurer practice (IndusInd) |
| Surveyor allocated | Within 24 hours of the claim report | IRDAI, verified |
| Survey carried out | Within 24 to 48 hours of allocation | Insurer practice |
| Survey report submitted | Within 15 days of allocation | IRDAI, verified |
| Claim decided | Within 7 days of receiving the survey report | IRDAI, verified |
| Payment settled | Within 3 working days of approval | POC sample |
| Grievance resolved | Within 14 days of receipt | IRDAI, verified |
| Grievance window after closure | 30 days | POC sample |

In real operations IRDAI requires surveyors to be allocated through the General Insurance Council's tech platform; the POC mocks this with its own panel picker ([Business Standard](https://business-standard.com/amp/finance/personal-finance/major-changes-made-by-regulator-in-general-insurance-check-details-124061200416_1.html), [Personalfn](https://www.personalfn.com/dwl/Insurance/new-irda-rules-for-motor-insurance-speedy-claims-mandatory-pay-as-you-drive-and-fair-practices)).

**Mandatory documents by claim type**

| Claim type | Documents |
| --- | --- |
| All types | Claim form, policy, RC, DL of the driver, ID and address proof |
| OD (accident) | Damage photos or video, garage estimate, then repair bills and payment receipts for reimbursement |
| Theft | FIR, final police report, non-traceable certificate, RTO acknowledgement, all original keys, signed discharge voucher |
| Total loss | Damage photos, estimate, RC original, RTO transfer forms and Form 35 with financier NOC if hypothecated (exact forms to confirm with an insurer) |
| Third party | FIR, third-party details and evidence, any court or MACT notice |
| PA | FIR, medical or post-mortem report, hospital bills, death certificate if fatal |

## Demo scenarios and seed data

Eight scripted scenarios cover every claim type, every route and every loop in the workflow. Each one can be started from a seeded claim or run live from FNOL. They are the presenter's script; each is one of the 16 build cases in the roadmap, or several combined.

| # | Scenario | Path through the app | What it shows |
| --- | --- | --- | --- |
| 1 | Minor bumper damage, cashless, low risk | FNOL → digital review by video → repair → adjudication → pay garage → close | The fast track, start to finish |
| 2 | Front-end collision, cashless, hidden damage | On-site survey → repair → supplement → reinspection → approved → pay garage | The hidden-damage loop and Gate 1 |
| 3 | Reimbursement claim at a non-network garage | Survey → customer pays garage → uploads bills → bills verified → pay claimant | The reimbursement payment path |
| 4 | Missing FIR and a blurry RC | Evidence check fails → request sent → customer re-uploads → triage | The missing-evidence loop and the document check |
| 5 | Car stolen from a parking lot | SIU review → wait for NTC and RTO letter → IDV valuation → pay claimant, or financier first if hypothecated | The theft path and multiple payees |
| 6 | Flood-damaged car, repair over 75% of IDV | Survey → total loss declared → salvage deducted → pay claimant | The total-loss path |
| 7 | Suspicious claim: reused photos and a policy 12 days old | Risk score above 60 → SIU confirms fraud → rejected with reasons | Fraud triage and rejection |
| 8 | Third-party injury with a disputed settlement | Legal review → adjudication → payment fails and is retried → closed → grievance → reconsideration | Legal route, payment exception and the dispute loop |

**Seed data**

- About 25 policies across hatchbacks, sedans and SUVs (private cars only, to match the rules), with a mix of add-ons, NCB levels and financiers.
- Mock IIB history for 8 of those vehicles, including 2 with repeat claims.
- 6 panel surveyors across Mumbai, Delhi, Bengaluru, Pune and Hyderabad, one with an expired licence to show the eligibility check.
- 5 partner garages and 1 non-network garage, with labour rates from ₹600 to ₹1,200 per hour.
- A parts price list of about 60 common parts with sample prices.
- Sample photos and documents for each scenario, including deliberately blurry and duplicated images.
- One demo user per role, with the authority limits from the rules section.
- 20 historical claims in mixed statuses so the dashboard and queues look lived in.

## Roadmap

The build goes case by case. Case 1 is a straightforward claim that the car owner reports and files, built end to end from first report to closure. Each later case adds one variation on top of everything already built, until every box, branch and loop in the slides is covered. The 16 cases fall into seven milestones, each closed by a gate.

```
M0 Foundation -> M1 Case 1 happy path (+ Gemini AI test) -> M2 Intake variations (Cases 2-4)
-> M3 Assessment variations (Cases 5-8) -> M4 Approval and payment variations (Cases 9-10)
-> M5 Risk and other claim types (Cases 11-15) -> M6 Disputes and demo readiness (Case 16)
Gate after each milestone: every case built so far passes end to end.
```

A case is done when it runs end to end in the app, an automated test drives the same path through the API on the mock provider, and every earlier case still passes. Durations are not set yet; I will estimate them per milestone once Milestone 0 is built.

**Case 1: the happy path**

The car owner reports a small accident in the app. The car goes to a network garage for cashless repair, damage is under ₹50,000, every document is right first time, there are no fraud signals, and the payment settles first time.

1. The owner opens the app and reports the loss in the chat. Gemini captures the details and suggests the claim type (OD).
2. The owner's mobile matches the policy in mock PAS, so the reporter is verified automatically and the customer service intake step is skipped.
3. Claims ops registers the claim: policy found in mock PAS, claim created in mock CMS, claim number issued and SLA clock started.
4. The owner uploads RC, DL, damage photos and a self-inspection video. Gemini checks each document, and all pass.
5. Triage confirms cover on the loss date, scores the claim low risk, and routes it to digital review because damage is under ₹50,000.
6. Claims ops reviews the video. Gemini lists the damaged parts and severity, and ops accepts the findings.
7. The garage submits its estimate. Ops compares it with the findings and authorises the repair scope (Gate 1). The garage repairs and submits the invoice, job card and completion photos.
8. Ops finalises the assessed loss with depreciation and the standard deductible. The handler approves within their limit, helped by Gemini's admissibility summary (Gate 2).
9. Finance verifies, authorises and pays the garage. The mock bank settles it first time and the payment is reconciled.
10. The settlement notice goes to the owner, the claim closes, and NCB is updated in mock PAS.

Case 1 uses four roles: customer, claims ops, garage and finance. All five AI tasks run on Gemini in it.

**Cases 2 to 16: one variation each**

| Case | Variation | What it adds to the build |
| --- | --- | --- |
| 2 | Someone other than the owner reports it: a driver, family member or partner garage, by call, WhatsApp or email | Customer service intake, reporter and driver verification, channel tagging |
| 3 | A document is missing or unreadable, such as no FIR or a blurry RC | Missing-evidence loop: request, re-upload, re-check |
| 4 | Hard stop at triage: policy not in force, invalid DL, or drunk driving per the FIR | Rejection with its reason and rule, and closing a rejected claim |
| 5 | Damage over ₹50,000 needs an on-site survey | Surveyor role and the full surveyor child map, with clarification and reinspection |
| 6 | The garage finds hidden damage during repair | Supplement, surveyor review and re-approval of scope |
| 7 | Reimbursement at a non-network garage | Survey before repair, customer-uploaded bills, payment to the claimant |
| 8 | Policy has add-ons and a voluntary deductible; some parts are not payable | Depreciation by age, zero-dep and consumables lines, customer share, partial approval |
| 9 | Claim above the handler's limit; payment above the finance checker's limit | Escalation through authority levels and a second approver in finance |
| 10 | The bank fails or returns the payment | Exceptions queue, re-verification, retry and reconciliation |
| 11 | Fraud signals score the claim high risk | SIU role and investigation; cleared claims continue, confirmed fraud is rejected |
| 12 | Repair cost over 75% of IDV | Total-loss valuation, salvage, RC cancellation, financier as payee |
| 13 | The car is stolen | Theft documents, SIU, waiting for the NTC and RTO letter, IDV settlement |
| 14 | Third-party injury or property damage | Legal role and liability review; the ending depends on the open MACT decision |
| 15 | Personal accident to the owner-driver | Specialist medical review and benefit payment |
| 16 | The customer disputes the settlement after closure | Grievance, human reconsideration or a new survey, and controlled reopening |

After Case 16, every stage, child map and loop in the slides has run in at least one case. Milestone 6 then adds the dashboard, the mock systems console and the scripted demo.

**AI test with Gemini, run alongside Case 1**

Case 1 is the first place damage vision and document check meet real images, so the AI test runs next to it. It takes one person about a week.

1. Confirm with KPMG that sending sample images to Gemini is allowed, through the project's own API key. Use no real customer data.
2. Build a test set of about 40 car damage photos and about 20 RC, DL and FIR images, including blurry ones and wrong document types. Write down the right answer for each before running it.
3. Run both tasks through the app's own AI functions, so the test code is reused in the build.
4. Score against these proposed pass marks:

| Task | Measure | Pass mark |
| --- | --- | --- |
| Damage vision | Damaged parts named correctly | 80% of photos |
| Damage vision | Repair or replace call matches the answer | 75% of parts |
| Document check | Document type identified | 95% |
| Document check | Registration number, name and DL validity read correctly | 90% |
| Document check | Blurry or unreadable image flagged | 90% |

If Gemini falls short, the AI stays a pre-fill that the person corrects, which the design already allows, and the demo uses photos where it performs well.

**How we will build it with Claude Code**

1. Put this document into the repo as the spec, with a `CLAUDE.md` that points to it and records the stack, conventions and commands.
2. Build one case at a time: extend the schema, services and screens only as far as that case needs.
3. Write tests for each status transition and each rule as it is built, so later cases cannot break earlier ones.
4. At each gate, run every case built so far by hand before starting the next milestone.

## Open decisions

Two decisions are made and three are open. None of the open ones blocks Milestone 0 or Case 1.

**Decided**

- **AI provider:** Gemini through the `google-genai` SDK, using the project's own Gemini API key. KPMG approval for sending sample images to Gemini still needs confirming before the AI test.
- **Tech stack:** modelled on agentic-los (see Architecture), built and run locally.

**Open**

- [ ] **Languages for FNOL chat:** English and Hindi are assumed; confirm whether more are needed.
- [ ] **Demo audience and date:** sets how much polish Milestone 6 needs and which cases to rehearse.
- [ ] **Third-party injury ending (Case 14):** in India these usually settle through a MACT award or Lok Adalat. Either add a step where legal records the award before finance pays, or keep the simpler legal review, adjudication and payment path.

**Assumptions to confirm**

- Approval happens at two gates: repair scope before repair, and the final amount after the invoice.
- Digital review is a survey with inspection type video or self-inspection, not a separate path.
- Several review routes can run at once and all merge at loss assessment.
- The settlement notice is sent before the claim is closed.
- Reimbursement claims at a non-network garage are surveyed before repair; the customer uploads the bills afterwards.
- Routing thresholds, fraud weights, authority limits and the payment SLA are samples; the regulatory values are verified.
