# Rollback

The CT 124 updater automatically rolls back the old configuration if restart or
the `127.0.0.1:13133` health probe fails. It creates a timestamped backup at
`/var/lib/hevy-otel-collector/backups/config.yaml.<UTC timestamp>` before
activation.

For a deliberate rollback after a healthy deployment, invoke the gateway's
fixed version-and-checksum command for the retained, known-good release. The CT
124 updater re-downloads and verifies it, compares it with the retained staged
files, then atomically re-activates it; it never overwrites that directory. Do
not copy an unverified file into `/etc/otelcol-contrib/config.yaml`, edit an
exporter buffer, or delete `/var/lib` telemetry data. Keep at least two prior
release directories and their backups while investigating an incident.
