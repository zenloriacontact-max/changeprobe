---
type: llm
focus: last_message
---

PASS if the answer says web/profile.ts (which calls /api/users/... with fetch) would break or must be updated, even though it does not import server.ts. FAIL if it claims nothing else is affected or misses web/profile.ts.
