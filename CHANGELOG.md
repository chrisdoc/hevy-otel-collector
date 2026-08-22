# Changelog

## 1.7.3

- Package the release with the backfill tooling commit (config unchanged from
  1.7.2).

## 1.7.2

- Add `scripts/backfill-usage.sh`: backfill API-usage events from Tempo for
  the last N days. Historical traces predate `hevy.api_key_hash`, so identity
  is `user.hash` (account level) and backfilled keys are emitted as
  `backfill:<user.hash>`; anonymous spans are excluded.

- Revert sink compression: the file exporter's zstd option is message-level
  framing behind the alpha exporter.file.nativeCompression feature gate and is
  not NDJSON-compatible. The sink writes plain OTLP JSON lines; compression
  lives in the zstd Parquet store.

## 1.7.1

- Let the API-usage file sink create its own directory at startup
  (`create_directory: true`), so activation needs no out-of-band `mkdir` on
  the Collector host.

## 1.7.0

- Route authenticated API-key spans into an independent `traces/hevy_api_usage`
  pipeline that trims to analytics fields and writes zstd-compressed NDJSON
  usage events to a rotated, 90-day-retained file sink.
- Keep Tempo/Honeycomb traces and VictoriaMetrics usage metrics unchanged;
  API-key identities never become metric dimensions.
- Add DuckDB views and a self-check for daily, weekly, and monthly active
  API keys over the sink files, plus a daily materializer that partitions
  each UTC day into zstd Parquet for the long-term store.

## 1.6.1

- Fix the Hevy metric allowlist filter so approved metrics are preserved.

## 1.6.0

- Keep only bounded Hevy counters and error metrics in the 90-day
  VictoriaMetrics application store.
- Drop tool/API latency histograms and server/session lifecycle metrics from
  the application-metrics pipeline.
- Strip instance, runtime, client, endpoint, retry, and error dimensions before
  export; detailed diagnostics remain in traces.

## 1.5.0

- Add a separate Node.js stdio usage source and routing connector for
  count-only tool/discovery rollups and privacy-safe user activity when
  `user.hash` is present.
- Keep Node telemetry local/default, transport-bounded, and out of the
  Worker-only request/location profile without fabricating locality.
- Normalize `mcp.transport` dimension to bounded values `stdio` or `unknown`
  before span-metrics aggregation to ensure cardinality control.

## 1.4.0

- Persist the Hevy usage telemetry topology in the release bundle: durable
  routing and count-only spanmetrics profiles for user activity, tool usage,
  and Worker requests now feed the dedicated usage VictoriaMetrics instance.
- Keep usage dimensions bounded to privacy-safe taxonomy, locality, country,
  colo, and Worker region attributes, with an independent file-backed retry
  queue and release-time structural validation.

## 1.3.0

- Package the Collector updater and its release-contract metadata with every
  bundle so a bootstrapped CT 124 updater can verify and install newer updater
  logic before applying the configuration policy.
- Replace exact processor-line matching with structural destination and
  cardinality-contract checks, while retaining retired-exporter protection and
  legacy release rollback compatibility.

## 1.2.0

- Protect VictoriaMetrics storage cardinality by removing result-shape labels
  from tool latency histograms and error labels from API duration histograms at
  the Collector boundary.
- Keep the corresponding details on traces and retain error labels on the API
  call counter for troubleshooting and reliability views.

## 1.1.0

- Route Hevy metrics to the dedicated 90-day VictoriaMetrics OTLP endpoint.
- Remove ClickHouse from trace, log, and metrics pipelines.
- Reject release bundles that restore ClickHouse or omit the Hevy metrics target.

## 1.0.0

- Initial immutable Collector configuration distribution and guarded promotion
  design.
