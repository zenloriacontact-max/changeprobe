#!/usr/bin/env bash
set -euo pipefail
python3 "$(cd "$(dirname "$0")" && pwd)/../../bench/make_fixture.py" acme-shop "$PWD"
