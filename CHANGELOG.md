# Changelog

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
