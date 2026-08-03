# Hevy OpenTelemetry Collector distribution

Versioned, reproducible configuration bundles for CT 124's
`otelcol-contrib` 0.156.0 service. Creating this repository does not change
live infrastructure; the protected workflow can promote only after the external
gateway, Tailscale policy, and environment prerequisites are configured.

## Operator runbook

1. Review and merge a configuration change to `main`. Pull requests only run
   validation; they never release or promote.
2. The serialized release workflow creates `v<VERSION>`, packages the exact
   merge commit, and records the archive checksum in the release assets.
3. After approval by the protected `otel-production` environment, CI joins
   Tailscale with OIDC and sends the fixed gateway command. It does not receive
   a Tailscale auth key.
4. The CT 100 gateway and CT 124 Collector both download and verify the same
   public GitHub release. CT 124 keeps its secrets in
   `/etc/otelcol-contrib/otelcol-contrib.conf`, stages the release, activates
   atomically, restarts the service, and requires a local health response.
5. If activation fails, CT 124 restores the timestamped prior configuration.
   See [rollback](docs/rollback.md).

Local validation requires Bash and Python 3:

```bash
python3 tests/test_repository.py
bash scripts/package-release.sh --output dist
```

The release and updater scripts intentionally require Bash (they use strict
mode and Bash argument validation); they are not POSIX `/bin/sh` scripts.

CT 124 must retain these secret-bearing environment variables outside Git:
`OTEL_INGEST_BEARER_TOKEN`, `OTEL_TINYBIRD_API_HOST`,
`OTEL_TINYBIRD_TOKEN`, and `OTEL_HONEYCOMB_TEAM`.

The CI job additionally validates the config with the pinned Collector image
and synthetic environment values. See [the architecture](docs/architecture.md)
and [Tailscale prerequisites](docs/tailscale-prerequisites.md) before enabling
promotion. CT 100 isolation is an external prerequisite and is not complete
merely because this repository exists.
