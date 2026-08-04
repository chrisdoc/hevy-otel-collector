# Architecture and activation

This repository publishes an immutable `v<version>` release for the
`chrisdoc/hevy-otel-collector` repository. A release contains:

- `hevy-otel-collector-<version>.tar.gz`, containing only `config/collector.yaml`
  and its manifest;
- `SHA256SUMS`, covering both the archive and standalone manifest; and
- `manifest.json`, which binds bundle version, source commit, configuration hash,
  schema version, release asset name, and `otelcol-contrib` `0.156.0`.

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
then stages the configuration under `/var/lib/hevy-otel-collector/releases/<version>`.

Activation atomically replaces `/etc/otelcol-contrib/config.yaml` with a symlink
to the staged config. The environment file remains
`/etc/otelcol-contrib/otelcol-contrib.conf` and is never changed by a release.
The updater restarts `otelcol-contrib.service`, probes `127.0.0.1:13133`, and
restores a timestamped backup on failure. Configuration releases are retained;
no data directory or exporter buffer is deleted.

The release configuration routes traces to Tempo, logs to Loki, and only
`service.name == "hevy-mcp"` metrics to the dedicated 90-day VictoriaMetrics
OTLP endpoint supplied by `OTEL_HEVY_VM_METRICS_ENDPOINT`. The Collector
updater validates those destination invariants before activation, so a later
release cannot silently restore a retired storage route.

After the service-name filter, the Hevy metrics pipeline applies
`transform/hevy_metrics_cardinality` before batching and export. This
metrics-only storage guard removes the result-shape attributes from
`mcp.tool.duration_ms` and `error_category`/`error_code` from
`hevy.api.duration_ms`, bounding VictoriaMetrics label cardinality without
changing traces, API-call counter labels, or session/startup metrics.
