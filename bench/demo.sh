#!/usr/bin/env bash
# Reproduce the README examples in a scratch directory (nothing outside it is written).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mktemp -d)"
export CHANGEPROBE_HOME="$WORK/home"
FC="python3 $HERE/../skills/changeprobe/scripts/changeprobe.py"
python3 "$HERE/make_fixture.py" acme-shop "$WORK/acme" >/dev/null
cd "$WORK/acme"
$FC impact src/billing/format.ts --delete
$FC fork --name route-rename >/dev/null
sed -i.bak 's#/api/users/:id#/api/profile/:id#' "$CHANGEPROBE_HOME"/projects/*/futures/route-rename/tree/src/server.ts
rm "$CHANGEPROBE_HOME"/projects/*/futures/route-rename/tree/src/server.ts.bak
$FC verify route-rename
$FC diff --future route-rename
$FC probe src/plugins/slack.ts
echo "scratch dir: $WORK"
