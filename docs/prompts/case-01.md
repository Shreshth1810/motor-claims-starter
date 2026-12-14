Read CLAUDE.md (including "Current status" and the Milestone 0 decisions), then these sections of
docs/BUILD_PLAN.md: App layout, Data model, Claim status flow, End-to-end walkthrough (stages 1 to 10 and the
three child maps), Rules and sample values, and Roadmap "Case 1: the happy path". Then look at what Milestone 0
built: config/, src/core/, src/adapters/, src/ai/, src/api/ and src/ui/.

Your task is Case 1 (the happy path), Milestone 1. Build only what this case needs. Do not build the variations
of Cases 2 to 16, such as customer service intake, missing-evidence requests, on-site survey, supplements,
escalation or payment exceptions. Where Case 1 passes a branch point, take the happy branch and leave the
others to their cases.

The case: Rohan Mehta (demo customer, policy PCP-2611001, Maruti Suzuki Swift MH 02 DN 4521, no zero-dep)
reports a small front-end accident in the app. The car goes to Speedline Motors (network garage, G-01) for
cashless repair. Damage is under Rs 50,000, every document passes first time, there are no fraud signals, and
the payment settles first time. Four roles act: customer, claims ops, garage and finance. All five AI tasks run.

Build the journey through the API and the screens, step by step:

1. FNOL (customer)
   - "Report a claim" becomes a chat. Each customer message calls intake_chat, and the reply, extracted fields
     and suggested claim type show beside the chat. Photos can be attached in the chat.
   - When the facts are complete, the customer confirms a summary and the claim opens at Intimated through
     the workflow engine. Channel is tagged "app". Attach the chat's AI results to the claim.
   - Rule: intimation more than 24 hours after the loss raises a late-intimation flag (from rules.yaml).

2. Automatic verification (system)
   - The reporter's mobile matches the policy holder in mock PAS, so the system actor moves the claim
     Intimated -> Registered and records why. No customer service step in this case.

3. Registration (claims ops)
   - Look up the policy in mock PAS by vehicle, mobile or policy number. Check that the loss date is inside
     the policy period and that there is no other claim on the same vehicle and loss date.
   - Create the claim in mock CMS, store the claim number, start the SLA clock, and move to Evidence pending.

4. Evidence (customer, then claims ops)
   - The checklist comes from rules.mandatory_documents("od"). The customer uploads RC, DL, damage photos and
     a self-inspection video. Files go to storage/uploads/<claim id>/.
   - check_document runs on each upload, and the checklist shows pass, fail or missing per document.
     Rule: the DL must be valid on the loss date.
   - Claims ops accepts or overrides each check. When every mandatory document has passed and been accepted,
     the claim moves to Under triage.
   - Garage estimate and repair bills are on the OD list but arrive later in this journey. Decide how the
     checklist handles documents that arrive after triage, and say so in your plan.

5. Triage (claims ops)
   - Cover check, fraud panel and route picker. The rules engine computes the signals, score and band from
     claim facts and IIB history. score_risk explains them, and the route comes from rules.route_claim.
     In this case the band is low and the route is digital review.
   - Ops confirms the claim type and route, and the claim moves to In review.

6. Digital review (claims ops)
   - analyse_damage runs on the photos and video. Ops corrects the parts list, accepts it, and the claim
     moves to In assessment.

7. Assessment and repair (garage, claims ops)
   - The garage (Speedline Motors, logged in as the garage role) submits an itemised estimate: parts from the
     parts catalogue, labour at its labour rate, paint and GST.
   - Ops compares the estimate with the accepted damage findings line by line, with mismatches flagged.
   - Ops authorises the repair scope and the app shows the insurer and customer shares (Gate 1). The claim
     moves to Scope approved.
   - The garage starts work (Repair in progress), then submits the final invoice, job card and completion
     photos. Ops matches the invoice to the approved scope, and the claim moves to Assessed.

8. Adjudication (claims ops handler)
   - The assessed amount is computed by the rules engine, never by the model: parts depreciation by material
     and vehicle age, labour at 0%, GST at 18% on parts and labour, and the standard deductible by engine cc.
     Put the GST rate in rules.yaml (sample value, not verified), add a rules function for this calculation,
     and unit-test it.
   - summarise_admissibility gives the handler the policy-grounded summary.
   - Rahul Verma (handler, Rs 50,000 limit) approves within his authority. Gate 2 uses rules.can_approve;
     escalation above the limit is Case 9. The claim moves to Payment in progress.

9. Payment (claims ops, finance)
   - Ops prepares the payment to the garage: approved net amount, payee, the garage's bank details.
   - Finance verifies (entitlement, payee, amount, duplicate check), authorises within the Rs 5,00,000
     checker limit, and issues it through the bank adapter. The mock bank settles it first time.
   - Finance reconciles the payment, and the claim moves to Settled. Use the payment sub-statuses from the plan
     (prepared, verified, authorised, issued, settled), with maker-checker: the person who prepares a payment
     cannot verify it.

10. Closure (claims ops)
    - A settlement notice with the payment reference goes to the customer through a mock channels adapter.
    - CMS is closed and NCB is reset in mock PAS (rules.next_ncb with an OD claim). The claim moves to Closed.
    - The customer's "My claims" and "Claim tracker" show the claim and its stages.

Across all steps:
- Every status change goes through the workflow engine. Every AI output is stored and must be accepted or
  overridden by a named person before it counts. The action bar shows only the actions this role may take in
  this status, and every API action checks the role and the status.
- The workspace tabs used by this case show real data: Summary, Policy & coverage, Documents, Survey (digital
  review), Assessment & repair, Adjudication, Payments, and Timeline & audit. The AI panel shows the current
  stage's result with Accept and Override.
- Work queues fill: each role sees the claims waiting for it.
- Update the canned mock outputs so they tell this story consistently: a front bumper and grille on
  MH 02 DN 4521, with an estimate under Rs 50,000.

Sample files: the demo needs synthetic RC and DL images, damage photos and a short video. Do not use real
customer data or real people's documents. Before you create or fetch any, ask me where they should come from.
The tests can use tiny generated files.

Test: tests/cases/test_case_01_happy_path.py drives the whole journey through the API on the mock provider,
switching roles as the case does. It asserts the status sequence, a claim_events row for every move, an
AIResult for each of the five tasks with a human decision, the assessed amount from the rules engine, a
settled and reconciled payment, CMS closed and NCB reset. Add unit tests for every new rule and service.

Done when:
- After `python scripts/seed.py` and `python run.py`, the whole of Case 1 can be clicked through in the app,
  switching roles with the role picker.
- `python -m pytest -q` passes offline, including the Case 1 test and every Milestone 0 test.
- With a key in .env.local and the provider set to gemini, the journey runs with real Gemini calls on the
  sample files. Report anything Gemini got wrong.
- CLAUDE.md "Current status" says Case 1 is done and lists anything left open.

Not in this case: the Gemini AI test (the 40-photo test set and the pass marks). It runs alongside Case 1 but
in its own session, after KPMG confirms that sample images may be sent to Gemini.

Work this way: first give me a plan. Include the API endpoints, the services, the shape of the claim JSON
(documents, estimate, assessment, payments), and the screens per role. List any new table, field or status
change; CLAUDE.md rule 10 says to ask before changing the data model. List anything in the plan that is
unclear or contradictory. Wait for my approval. Then build in small steps, run the tests as you go, commit at
the end, and finish with a short summary of what was built and how to demo it.
