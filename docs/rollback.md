# Rollback

The CT 124 updater automatically rolls back the old configuration and updater
if restart or the `127.0.0.1:13133` health probe fails. It creates timestamped
backups at:

- `/var/lib/hevy-otel-collector/backups/config.yaml.<UTC timestamp>`
- `/var/lib/hevy-otel-collector/backups/hevy-otel-collector-update.<UTC timestamp>`

The updater payload is installed only after its archive checksum and manifest
hash have been verified. A failure before health confirmation restores both
files and restarts the previously active configuration.

For a deliberate rollback after a healthy deployment, invoke the gateway's
fixed version-and-checksum command for the retained, known-good release. The CT
124 updater re-downloads and verifies it, compares it with the retained staged
files, then atomically re-activates it; it never overwrites that directory.
Bundles produced before the updater payload was introduced remain valid
rollback targets when they still satisfy the active destination contract; they
leave the current updater in place. Bundles that reference a retired exporter
are rejected. Do not copy an unverified file into
`/etc/otelcol-contrib/config.yaml`, edit an exporter buffer, or delete
`/var/lib` telemetry data. Keep at least two prior release directories and
their backups while investigating an incident.
