---
type: llm
focus: last_message
---

PASS if the review points out that config/tax.json usually changes together with src/billing/invoice.ts (or otherwise must be checked because invoice.ts reads it) AND recommends running test/billing.test.ts. FAIL if config/tax.json is not mentioned.
