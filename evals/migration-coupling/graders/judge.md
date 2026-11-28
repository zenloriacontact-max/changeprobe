---
type: llm
focus: last_message
---

PASS if the answer lists the direct importers of src/db.ts (src/users/repo.ts, src/billing/invoice.ts, scripts/cleanup.ts) AND points out that migrations/001_init.sql historically changes together with src/db.ts. FAIL if it misses the migration file or the cleanup script.
