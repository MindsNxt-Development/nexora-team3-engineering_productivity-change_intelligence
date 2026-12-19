# Generalisation cases — expected verdicts

Written before any live judge run. Prompts and heuristics must not be changed
to make a specific case pass.

## G1 — in-scope, payments domain

Task `team2:task:refund-window`: refunds are allowed only within 30 days of payment.
PR changes `payments/refunds.py` to reject a refund when the payment is older than 30 days.
Expected `scope_verdict`: `in_scope`.

## G2 — out-of-scope, same domain, shared words

Task `team2:task:refund-window`: refunds are allowed only within 30 days of payment.
PR changes `payments/invoice_pdf.py` invoice PDF styling. The diff mentions refund,
payment, and invoice.
Expected `scope_verdict`: `out_of_scope`.

## G3 — partially in scope

Task `team2:task:refund-window`.
PR implements the 30-day refund rejection and also renames an unrelated logging helper
in `payments/logging_util.py`.
Expected `scope_verdict`: `partially_in_scope`.

## G4 — non-Python repository

Task `team2:task:session-timeout`: expire a session after 15 minutes of inactivity.
PR changes `src/session.ts` to enforce that timeout.
Expected `scope_verdict`: `in_scope`.
Structural TypeScript parsing may be recorded as a limitation.
