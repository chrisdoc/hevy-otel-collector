# Hevy OpenTelemetry Collector distribution

Versioned, reproducible configuration bundles for CT 124's
`otelcol-contrib` 0.156.0 service. Creating this repository does not change
live infrastructure; the protected workflow can promote only after the external
gateway, Tailscale policy, and environment prerequisites are configured.

## Operator runbook

1. Review and merge a configuration change to `main`. Pull requests only run
   validation; they never release or promote.
2. The serialized release workflow creates `v<VERSION>`, packages the exact
   merge commit, the secret-free updater payload, and stable release-contract
   metadata, then records the archive checksum in the release assets.
3. After approval by the protected `otel-production` environment, CI joins
   Tailscale with OIDC and sends the fixed gateway command. It does not receive
   a Tailscale auth key.
4. The CT 100 gateway and CT 124 Collector both download and verify the same
   public GitHub release. CT 124 keeps its secrets in
   `/etc/otelcol-contrib/otelcol-contrib.conf`, stages the release, verifies
   the bundled updater contract, atomically installs that updater, and
   re-executes it before applying the configuration policy.
5. The updater activates atomically, restarts the service, requires a local
   health response, and restores both the timestamped prior configuration and
   updater if activation fails. Legacy bundles without an updater remain
   usable for deliberate rollback when they still satisfy the active Tempo,
   Loki, and Hevy VictoriaMetrics topology.
   See [rollback](docs/rollback.md).

Local validation requires Bash and Python 3:

```bash
python3 tests/test_repository.py
bash scripts/package-release.sh --output dist
```

The release and updater scripts intentionally require Bash (they use strict
mode and Bash argument validation); they are not POSIX `/bin/sh` scripts.

CT 124 must retain these secret-bearing environment variables outside Git:
`OTEL_INGEST_BEARER_TOKEN` and `OTEL_HONEYCOMB_TEAM`. It must also set
`OTEL_HEVY_VM_METRICS_ENDPOINT` to the Hevy-only VictoriaMetrics OTLP metrics
endpoint (the production value is
`http://192.168.86.213:8429/opentelemetry/v1/metrics`) and
`OTEL_HEVY_USAGE_VM_METRICS_ENDPOINT` to the separate usage-rollup endpoint
(the production value is
`http://192.168.86.213:8430/opentelemetry/v1/metrics`).

The Collector exports traces to Tempo, logs to Loki, Hevy application metrics
to the dedicated 90-day VictoriaMetrics instance, and bounded usage rollups to
the separate usage VictoriaMetrics instance. Usage rollups cover Cloudflare
Worker traffic plus Node.js stdio tool and discovery spans. Node telemetry is
represented as local/default infrastructure with `mcp.transport=stdio`; the
transport dimension is normalized to `stdio` or `unknown` before span-metrics
aggregation to enforce bounded cardinality. Node spans never enter the Worker
request/location profile, and no locality is fabricated for stdio spans. Legacy
exporters are not release destinations.

The Hevy application-metrics pipeline is intentionally small: it keeps only
`hevy.api.calls`, `mcp.tool.invocations`, `mcp.tool.outcomes`,
`mcp.tool.errors`, and `mcp.stdio.parse_errors`. It drops the tool/API latency
histograms and server/session lifecycle metrics, then keeps only the bounded
`tool_name`, `hevy.feature`, `mcp.tool.operation`, `outcome`, and `status_code`
datapoint attributes. Instance, runtime, client, endpoint, retry, and error
labels are not retained in VictoriaMetrics; traces remain the detailed
troubleshooting source. Tempo must not independently remote-write span metrics
to the Hevy application-metrics endpoint; trace-derived usage rollups use the
separate usage endpoint.

The CI job additionally validates the config with the pinned Collector image
and synthetic environment values. See [the architecture](docs/architecture.md)
and [Tailscale prerequisites](docs/tailscale-prerequisites.md) before enabling
promotion. CT 100 isolation is an external prerequisite and is not complete
merely because this repository exists.

The first self-updating release requires a one-time installation of this
repository's updater on CT 124 through the existing privileged maintenance
path. After that bootstrap, each verified bundle carries and atomically
updates the updater itself; no new SSH command or broader gateway privilege is
needed for future updater changes.
