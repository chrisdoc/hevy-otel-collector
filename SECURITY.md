# Security policy

Do not commit exporter credentials, bearer tokens, host private keys, or a
verified host-key line. The Collector config and all CI tests use environment
placeholders or synthetic values only.

Treat GitHub release checksums and the manifest as the deployment trust
boundary. Report suspected disclosure or release-integrity issues privately to
the repository owner; rotate affected external credentials outside this
repository.
