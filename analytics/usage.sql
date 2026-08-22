-- API-key usage analytics over the Collector's file sink.
--
-- The Collector writes one plain OTLP JSON line per batch to
-- /var/lib/otelcol-contrib/api_usage/api_usage.json (rotated files keep
-- the api_usage*.json glob). DuckDB reads that NDJSON directly; Parquet
-- with daily partitions is the primary long-term store, materialized daily
-- by scripts/hevy-usage-materialize.sh, so the Collector never touches
-- DuckDB and no raw API key ever leaves the Collector host.
--
-- Note: the file exporter's `compression: zstd` option is message-level
-- framing behind the alpha exporter.file.nativeCompression feature gate and
-- is not NDJSON-compatible, so the sink stays uncompressed; compression
-- lives in the zstd Parquet store.
--
-- Usage: duckdb < usage.sql
-- The file sink glob and materialization root can be overridden:
--   duckdb -c "set variable usage_glob='/var/lib/otelcol-contrib/api_usage/api_usage*.json'"
--   duckdb -c "set variable usage_materialize='/var/lib/hevy-analytics/usage'"

-- One row per traced span that reached the API-key usage route.
CREATE OR REPLACE VIEW api_usage_events AS
SELECT
    to_timestamp(TRY_CAST(s.unnest.starttimeunixnano AS BIGINT) / 1000000000.0)::TIMESTAMP AS ts,
    list_filter(s.unnest.attributes, lambda param: param.key = 'hevy.api_key_hash')[1].value.stringValue AS api_key_hash,
    list_filter(s.unnest.attributes, lambda param: param.key = 'user.hash')[1].value.stringValue AS user_hash,
    list_filter(rs.unnest.resource.attributes, lambda param: param.key = 'service.name')[1].value.stringValue AS service,
    s.unnest.name AS span_name,
    list_filter(s.unnest.attributes, lambda param: param.key = 'http.request.method')[1].value.stringValue AS method,
    list_filter(s.unnest.attributes, lambda param: param.key = 'url.path')[1].value.stringValue AS endpoint,
    list_filter(s.unnest.attributes, lambda param: param.key = 'mcp.tool.name')[1].value.stringValue AS tool,
    s.unnest.status.code AS status_code
FROM read_ndjson_auto(getvariable('usage_glob')) AS line,
     UNNEST(line.resourceSpans) AS rs,
     UNNEST(rs.unnest.scopespans) AS ss,
     UNNEST(ss.unnest.spans) AS s
WHERE s.unnest.attributes IS NOT NULL
  AND list_filter(s.unnest.attributes, lambda param: param.key = 'hevy.api_key_hash')[1].value.stringValue IS NOT NULL;

-- One record per active identity per UTC day (plan section 6). DAU is then a
-- plain count; user_hash keeps account-level activity distinguishable.
CREATE OR REPLACE VIEW daily_api_usage AS
SELECT
    CAST(ts AS DATE) AS date,
    api_key_hash,
    ANY_VALUE(user_hash) AS user_hash,
    ANY_VALUE(service) AS service,
    count(*) AS requests
FROM api_usage_events
GROUP BY date, api_key_hash;

-- DAU / WAU / MAU and key lifecycle per UTC day.
CREATE OR REPLACE VIEW api_usage_kpis AS
SELECT
    d.date,
    count(*) AS dau,
    count(DISTINCT d.user_hash) AS dau_accounts,
    (SELECT count(*) FROM daily_api_usage WHERE date > d.date - INTERVAL 7 DAY AND date <= d.date) AS wau,
    (SELECT count(DISTINCT user_hash) FROM daily_api_usage WHERE date > d.date - INTERVAL 7 DAY AND date <= d.date) AS wau_accounts,
    (SELECT count(*) FROM daily_api_usage WHERE date > d.date - INTERVAL 30 DAY AND date <= d.date) AS mau,
    (SELECT count(DISTINCT user_hash) FROM daily_api_usage WHERE date > d.date - INTERVAL 30 DAY AND date <= d.date) AS mau_accounts,
    round(100.0 * count(*) / NULLIF((SELECT count(*) FROM daily_api_usage WHERE date > d.date - INTERVAL 30 DAY AND date <= d.date), 0), 1) AS dau_mau_pct,
    count(*) FILTER (WHERE first_seen = d.date) AS new_keys,
    count(*) - count(*) FILTER (WHERE first_seen = d.date) AS returning_keys
FROM (
    SELECT *, min(date) OVER (PARTITION BY api_key_hash) AS first_seen
    FROM daily_api_usage
) AS d
GROUP BY d.date
ORDER BY d.date;

-- Activity per active API key per day.
CREATE OR REPLACE VIEW api_usage_per_key AS
SELECT
    CAST(ts AS DATE) AS date,
    api_key_hash,
    service,
    count(*) AS requests,
    count(DISTINCT endpoint) AS endpoints,
    count(DISTINCT tool) AS tools,
    count(*) FILTER (WHERE status_code = 2) AS errors
FROM api_usage_events
GROUP BY ALL
ORDER BY date, requests DESC;

-- Optional: materialize a day's active identities as daily-partitioned
-- Parquet (plan section 5). Prefer scripts/hevy-usage-materialize.sh, which
-- runs this after each UTC day completes with zstd default compression:
--   COPY (
--       SELECT date, api_key_hash, user_hash
--       FROM daily_api_usage
--       WHERE date = DATE '2026-08-22'
--   ) TO '/var/lib/hevy-analytics/usage'
--     (FORMAT PARQUET, PARTITION_BY date, OVERWRITE_OR_IGNORE);
-- Query the store: SELECT * FROM read_parquet('/var/lib/hevy-analytics/usage/**');
-- Retention: raw sink files 90 days (Collector rotation), materialized
-- partitions 12-24 months, monthly aggregates kept indefinitely.