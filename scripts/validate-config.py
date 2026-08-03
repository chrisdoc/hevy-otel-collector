#!/usr/bin/env python3
"""Dependency-free structural checks for the release configuration."""
from __future__ import annotations

from pathlib import Path
import re
import sys


config = Path(__file__).resolve().parents[1] / "config" / "collector.yaml"
text = config.read_text()
required = (
    "extensions:\n  health_check:\n    endpoint: 0.0.0.0:13133",
    "bearertokenauth:",
    "file_storage/tempo:",
    "file_storage/honeycomb:",
    "OTEL_INGEST_BEARER_TOKEN",
    "OTEL_HONEYCOMB_TEAM",
    "filter/hevy_mcp_noise",
    "transform/cloudflare_worker_resource",
    "syslog:",
    "clickhouse:",
    "otlphttp/loki:",
    "otlp/tempo:",
    "otlphttp/honeycomb",
    "resource/router:",
    "traces:\n      receivers: [otlp]",
    "logs:\n      receivers: [syslog, otlp]",
    "metrics:\n      receivers: [otlp]",
    "prometheus:",
)
missing = [item for item in required if item not in text]
if missing:
    raise SystemExit(f"missing required Collector configuration: {missing}")

if "tiny" + "bird" in text.lower():
    raise SystemExit("Collector distribution must not reference the removed exporter")

service_start = text.find("service:\n")
pipeline_start = text.find("    traces:\n", service_start)
pipeline_end = text.find("    logs:\n", pipeline_start)
if pipeline_start == -1 or pipeline_end == -1:
    raise SystemExit("traces pipeline is missing")
body = text[pipeline_start:pipeline_end]
for earlier, later in (
    ("filter/hevy_mcp_noise", "transform/cloudflare_worker_resource"),
    ("transform/cloudflare_worker_resource", "batch"),
):
    if body.index(earlier) >= body.index(later):
        raise SystemExit(f"traces processor order must be {earlier} before {later}")

if "exporters: [clickhouse, otlp/tempo, otlphttp/honeycomb]" not in body:
    raise SystemExit("traces exporters do not match the supported destinations")
if "exporters: [clickhouse]" not in text[pipeline_end:]:
    raise SystemExit("metrics must retain ClickHouse export")

if re.search(r"Bearer\s+(?!\$\{OTEL_INGEST_BEARER_TOKEN\})[A-Za-z0-9._~-]{12,}", text):
    raise SystemExit("config contains a bearer token literal")
print("config structure and transform ordering are valid")
