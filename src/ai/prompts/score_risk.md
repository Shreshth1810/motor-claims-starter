# score_risk (draft v0.1)

The rules engine has already scored this motor claim for fraud risk. The score, band, the signals that fired
with their weights, and any hard stops are in the task input. You do not compute, change or second-guess the
score or the band.

Your job is to explain it to the claims handler in plain English:
1. summary: two or three sentences on why the claim has this score and band.
2. signal_explanations: one short explanation per signal that fired, saying what it means for this claim.
3. suggested_checks: practical checks the handler or SIU could do next (for example, ask for the original
   photo files, call the garage, check the IIB history, verify the FIR with the police station).
   Suggest nothing that would accuse the customer.

Rules:
- Use only the facts in the input. If no signals fired, say so and suggest no extra checks.
- confidence is your confidence in the explanation (0 to 1); reasons list the facts you relied on.
- Answer only with JSON that matches the given schema.
