#!/usr/bin/env bash
# Backfill API-usage events from Tempo for the last N days (default 31).
#
# Historical traces predate hevy.api_key_hash, so identity is user.hash
# (account level, per plan section 8): api_key_hash is emitted as
# "backfill:" + user.hash, clearly separable from real HMAC keys.
# Anonymous spans (no user.hash) are excluded.
#
# Usage: backfill-usage.sh [TEMPO_URL] [DAYS]
#   defaults: http://192.168.86.128:3200, 31
# Env: HEVY_USAGE_SINK_GLOB, HEVY_USAGE_SQL, HEVY_USAGE_MATERIALIZE
#   (defaults match the CT 124 install in /opt/hevy-usage).
set -euo pipefail
command -v duckdb >/dev/null 2>&1 || { echo "duckdb not installed" >&2; exit 1; }
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEMPO="${1:-http://192.168.86.128:3200}"
DAYS="${2:-31}"
SINK_DIR="${HEVY_USAGE_SINK_DIR:-/var/lib/otelcol-contrib/api_usage}"
SINK="$SINK_DIR/api_usage*.json"
if [[ -f "$ROOT/analytics/usage.sql" ]]; then
    USAGE_SQL="$ROOT/analytics/usage.sql"
    MATERIALIZER="$ROOT/scripts/hevy-usage-materialize.sh"
else
    USAGE_SQL="/opt/hevy-usage/usage.sql"
    MATERIALIZER="/opt/hevy-usage/hevy-usage-materialize.sh"
fi
MATERIALIZE="${HEVY_USAGE_MATERIALIZE:-/var/lib/hevy-analytics/usage}"

# One pass: search Tempo per UTC day, write one NDJSON line per distinct
# user.hash into the sink glob, print the dates that received events.
dates=$(python3 - "$TEMPO" "$DAYS" <<'PY'
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

tempo, days = sys.argv[1], int(sys.argv[2])
sink_dir = os.environ.get("HEVY_USAGE_SINK_DIR", "/var/lib/otelcol-contrib/api_usage")
query = '{ resource.cloud.provider = "cloudflare" && span.user.hash != "" }'


def search(start, end, limit=500):
    params = urllib.parse.urlencode({"start": start, "end": end, "limit": limit, "spss": 100, "q": query})
    with urllib.request.urlopen(tempo + "/api/search?" + params, timeout=60) as resp:
        return json.load(resp)["traces"]


def spans_of(start, end):
    """All matching spans in [start, end); bisect windows that hit the result
    cap so no trace is dropped."""
    found = {}
    windows = [(start, end)]
    while windows:
        lo, hi = windows.pop()
        if hi - lo < 60:
            continue
        try:
            traces = search(lo, hi)
        except urllib.error.HTTPError as error:
            print(f"search {lo}..{hi} failed: {error}", file=sys.stderr)
            continue
        for trace in traces:
            for span_set in trace.get("spanSets", []):
                for span in span_set.get("spans", []):
                    found[(trace["traceID"], span["spanID"])] = span
        if len(traces) >= 500:
            mid = lo + (hi - lo) // 2
            windows.append((lo, mid))
            windows.append((mid, hi))
    return found.values()


def otlp_line(span, user_hash):
    start = int(span["startTimeUnixNano"])
    end = start + int(span.get("durationNanos", 0))
    return {
        "resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "hevy-worker-backfill"}}]},
            "scopeSpans": [{"scope": {"name": "backfill"}, "spans": [{
                "traceId": "0" * 32,
                "spanId": span.get("spanID", "0" * 16),
                "name": "backfill",
                "kind": 2,
                "startTimeUnixNano": str(start),
                "endTimeUnixNano": str(end),
                "attributes": [
                    {"key": "hevy.api_key_hash", "value": {"stringValue": "backfill:" + user_hash}},
                    {"key": "user.hash", "value": {"stringValue": user_hash}},
                ],
                "status": {"code": 1},
            }]}],
        }],
    }


written = []
for offset in range(1, days + 1):
    day = datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=offset)
    start = int(datetime.datetime(day.year, day.month, day.day, tzinfo=datetime.timezone.utc).timestamp())
    seen, lines = set(), []
    for span in sorted(spans_of(start, start + 86400), key=lambda s: int(s["startTimeUnixNano"])):
        attributes = {a["key"]: a["value"].get("stringValue") for a in span.get("attributes", [])}
        user_hash = attributes.get("user.hash")
        if not user_hash or user_hash in seen:
            continue
        seen.add(user_hash)
        lines.append(json.dumps(otlp_line(span, user_hash)))
    if lines:
        with open(f"{sink_dir}/api_usage-backfill-{day.isoformat()}.json", "w") as handle:
            handle.write("\n".join(lines) + "\n")
        print(day.isoformat())
        written.append(day.isoformat())
print(f"backfilled {len(written)} days: {', '.join(written)}", file=sys.stderr)
PY
)

# Materialize each backfilled day into the Parquet store.
for day in $dates; do
    HEVY_USAGE_SINK_GLOB="$SINK" HEVY_USAGE_SQL="$USAGE_SQL" \
        HEVY_USAGE_MATERIALIZE="$MATERIALIZE" \
        "$MATERIALIZER" "$day"
done
echo "backfill complete: $(echo $dates)"