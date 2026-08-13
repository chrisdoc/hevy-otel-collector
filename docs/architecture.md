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
