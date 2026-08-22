#!/usr/bin/env bash
# Materialize one UTC day of API-key usage events as daily-partitioned Parquet
# (zstd, DuckDB's default), the long-term analytics store. Idempotent: rerun
# for the same date replaces nothing already there.
#
# Usage: hevy-usage-materialize.sh [YYYY-MM-DD]   (default: yesterday, UTC)
# Env:   HEVY_USAGE_SINK_GLOB    raw sink glob (default below)
#        HEVY_USAGE_MATERIALIZE  Parquet store root (default below)
#        HEVY_USAGE_SQL          path to analytics/usage.sql (default below)
#
# Schedule with cron on the host that runs duckdb, e.g.:
#   12 0 * * *  /usr/local/sbin/hevy-usage-materialize.sh
set -euo pipefail
command -v duckdb >/dev/null 2>&1 || { echo "duckdb not installed" >&2; exit 1; }
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATE="${1:-$(date -u -d yesterday +%F 2>/dev/null || date -u -v-1d +%F)}"
SINK_GLOB="${HEVY_USAGE_SINK_GLOB:-/var/lib/otelcol-contrib/api_usage/api_usage*.json}"
MATERIALIZE="${HEVY_USAGE_MATERIALIZE:-/var/lib/hevy-analytics/usage}"
USAGE_SQL="${HEVY_USAGE_SQL:-$ROOT/analytics/usage.sql}"
duckdb <<SQL
set variable usage_glob='$SINK_GLOB';
.read '$USAGE_SQL'
COPY (
    SELECT date, api_key_hash, user_hash
    FROM daily_api_usage
    WHERE date = DATE '$DATE'
) TO '$MATERIALIZE' (FORMAT PARQUET, PARTITION_BY date, OVERWRITE_OR_IGNORE);
SQL
echo "materialized $DATE into $MATERIALIZE"