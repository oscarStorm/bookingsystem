#!/usr/bin/env bash
# Query the availability endpoint of a RUNNING backend and pretty-print the
# slots in the restaurant's local timezone.
#
# Usage:
#   scripts/api-availability.sh [date] [party_size]
#     date        YYYY-MM-DD, defaults to next Tuesday (Monday is closed in the seed)
#     party_size  defaults to 4
#
# The backend must be running, e.g.:
#   cd backend && set -a && . ../.env && set +a && .venv/bin/uvicorn app.main:app --port 8000
#
# BASE_URL overrides the target, default http://localhost:8000 — which works
# both in host-dev mode (uvicorn on the host) and in the full-stack Compose
# mode (app published on localhost:8000), so no mode switch is needed here.
set -euo pipefail

DATE="${1:-$(date -d 'next tuesday' +%F)}"
PARTY_SIZE="${2:-4}"
BASE_URL="${BASE_URL:-http://localhost:8000}"

echo "GET $BASE_URL/api/availability?date=$DATE&party_size=$PARTY_SIZE"
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
curl -sf "$BASE_URL/api/availability?date=$DATE&party_size=$PARTY_SIZE" > "$TMP"
python3 - "$TMP" <<'PY'
import json, sys
from datetime import datetime
from zoneinfo import ZoneInfo

body = json.load(open(sys.argv[1]))
tz = ZoneInfo(body.get("timezone", "Europe/Copenhagen"))
print(f"date={body['date']}  party_size={body['party_size']}  timezone={body['timezone']}")
slots = body["slots"]
if not slots:
    print("slots: (none — closed day, outside the horizon, or party too large)")
else:
    print(f"slots: {len(slots)} bookable start times")
    for s in slots:
        local = datetime.fromisoformat(s).astimezone(tz)
        print(f"  {local:%H:%M} local  ({s})")
PY
