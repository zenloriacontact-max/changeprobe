#!/usr/bin/env bash
set -euo pipefail
python3 "$(cd "$(dirname "$0")" && pwd)/../../bench/make_fixture.py" acme-shop "$PWD"
python3 - <<'PY'
p = "src/billing/invoice.ts"
s = open(p).read().replace("Math.round(", "Math.floor(")
open(p, "w").write(s)
PY
