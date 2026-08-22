# Architecture and activation

This repository publishes an immutable `v<version>` release for the
`chrisdoc/hevy-otel-collector` repository. A release contains:

- `hevy-otel-collector-<version>.tar.gz`, containing only
  `config/collector.yaml`, `manifest.json`, and the secret-free
  `scripts/hevy-otel-collector-update` payload;
- `SHA256SUMS`, covering both the archive and standalone manifest; and
- `manifest.json`, which binds bundle version, source commit, configuration and
  updater hashes, stable release/updater contract versions, schema version,
  release asset name, and `otelcol-contrib` `0.156.0`.

The CI runner becomes the tagged, ephemeral Tailscale identity
`tag:ci-otel-deployer` through GitHub OIDC federation. It can issue exactly one
remote command to gateway CT 100 (Tailscale `100.83.92.121`, LAN
`192.168.86.117`):

```text
/usr/local/sbin/hevy-otel-gateway-update --version <semver> --sha256 <hex>
```

The gateway downloads and verifies the public release before it uses a
pinned-host-key SSH connection to `otel-deploy@192.168.86.124`. That restricted
account can invoke only the Collector updater. CT 124 independently downloads,
checks `SHA256SUMS`, verifies the CI-provided archive hash, checks the manifest,
then stages the configuration and updater under
`/var/lib/hevy-otel-collector/releases/<version>`. The installed updater
verifies the bundle before atomically replacing its own root-owned file and
re-executing with the original arguments. The re-executed updater applies the
stable structural policy and only then activates the configuration.

Activation atomically replaces `/etc/otelcol-contrib/config.yaml` with a symlink
to the staged config. The environment file remains
`/etc/otelcol-contrib/otelcol-contrib.conf` and is never changed by a release.
The updater restarts `otelcol-contrib.service`, probes `127.0.0.1:13133`, and
restores timestamped configuration and updater backups on failure.
Configuration releases are retained; no data directory or exporter buffer is
deleted. Bundles produced before the updater payload was introduced remain
valid rollback targets when they still satisfy the active destination contract;
bundles that reference a retired exporter continue to fail closed.

The release configuration routes traces to Tempo, logs to Loki, and only
`service.name == "hevy-mcp"` application metrics to the dedicated 90-day
VictoriaMetrics OTLP endpoint supplied by `OTEL_HEVY_VM_METRICS_ENDPOINT`.
Cloudflare Worker spans are copied into three independent, count-only
spanmetrics profiles for user activity, tool usage, and Worker requests. Node
`hevy-mcp` stdio spans enter a separate source branch that bypasses the Worker
resource transform and a separate routing connector; tool and discovery spans
join the shared tool-usage profile, while spans with `user.hash` join user
activity. The `mcp.transport`
dimension is normalized to `stdio` or `unknown` before span-metrics aggregation
to ensure bounded cardinality. Node series use the local/default
`cloud.provider` dimension. They never enter the Worker request/location
profile, and the Node branch does not synthesize locality attributes. The
profiles retain only bounded taxonomy, locality, country, colo, Worker region,
and transport dimensions; user hashes are present only on the user-activity
profile. The resulting usage metrics are sent through a durable file-backed
queue to the separate VictoriaMetrics endpoint supplied by
`OTEL_HEVY_USAGE_VM_METRICS_ENDPOINT`. The Collector updater validates both
storage destinations, both Worker and Node usage routing roles, and routing
predicate-to-destination associations before activation, so a later release
cannot silently restore a retired storage route, drop the usage rollups, or
route user-activity or tool-usage spans to the Worker request profile.

Authenticated API requests are also copied into an independent usage-event
route. The application stamps server spans with `hevy.api_key_hash` — an
HMAC-SHA256 of the API key derived outside the Collector — and the routing
connector copies Cloudflare server spans that carry it into the
`traces/hevy_api_usage` pipeline. The raw API key never enters telemetry;
`user.hash` is retained alongside so account-level and key-level activity stay
distinguishable. The pipeline trims resource and span attributes to the fields
needed for analytics and writes one OTLP JSON line per batch to
`/var/lib/otelcol-contrib/api_usage/api_usage.json` through the `file`
exporter, which creates the directory itself at startup. Rotation bounds the
raw dataset to 100 MB per file with 10 backups and 90 days of retention.
Tempo and Honeycomb keep receiving complete traces unchanged; API-key usage
events are persisted independently and never become VictoriaMetrics
dimensions, so DAU/MAU counting does not add high-cardinality series.

The file exporter's `compression: zstd` option is message-level framing
behind the alpha `exporter.file.nativeCompression` feature gate and is not
NDJSON-compatible, so the sink stays uncompressed; compression lives in the
materialized store.

DuckDB is not part of the Collector. `analytics/usage.sql` reads the sink's
NDJSON files directly (`api_usage*.json` glob), unnests them into one
`api_usage_events` row per span, and derives `daily_api_usage` (one record per
UTC date and API key), `api_usage_kpis` (DAU, WAU = trailing 7 days, MAU =
trailing 30 days, DAU/MAU ratio, new and returning keys, and account-level
counts), and `api_usage_per_key`. `scripts/hevy-usage-materialize.sh` runs
daily from cron and materializes each UTC day as zstd-compressed,
daily-partitioned Parquet under `/var/lib/hevy-analytics/usage`, the
long-term analytics store that `read_parquet` queries directly. The Collector
updater requires the API-key route, the field-trimming pipeline, and the file
sink's bounded retention window, so a later release cannot silently
drop the usage stream or reintroduce an unbounded one. Raw usage events are retained for 90
days by Collector rotation; materialized daily partitions should be retained
for 12–24 months and monthly aggregates indefinitely, per operational policy.

After the service-name filter, the Hevy metrics pipeline applies an explicit
allowlist before batching and export. It retains only
`hevy.api.calls`, `mcp.tool.invocations`, `mcp.tool.outcomes`,
`mcp.tool.errors`, and `mcp.stdio.parse_errors`; latency histograms and
server/session lifecycle metrics are intentionally dropped. A datapoint
allowlist retains only `tool_name`, `hevy.feature`, `mcp.tool.operation`,
`outcome`, and `status_code`, while resource attributes are reduced to the
fixed service name. Detailed endpoint, retry, error, client, runtime, and
instance information remains available in traces rather than the 90-day
metrics store. The usage pipeline separately removes non-analysis resource
attributes before export; its spanmetrics profiles disable histograms and
its count-only rollups remain the sole trace-derived metrics destination.
Tempo's metrics-generator remote-write to the application-metrics endpoint is
an external operational setting and must remain disabled.
