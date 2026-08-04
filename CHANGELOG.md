# Changelog

## 1.1.0

- Route Hevy metrics to the dedicated 90-day VictoriaMetrics OTLP endpoint.
- Remove ClickHouse from trace, log, and metrics pipelines.
- Reject release bundles that restore ClickHouse or omit the Hevy metrics target.

## 1.0.0

- Initial immutable Collector configuration distribution and guarded promotion
  design.
