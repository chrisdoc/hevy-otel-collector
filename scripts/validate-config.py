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
    "OTEL_HEVY_VM_METRICS_ENDPOINT",
    "OTEL_HEVY_USAGE_VM_METRICS_ENDPOINT",
    "OTEL_HONEYCOMB_TEAM",
    "filter/hevy_mcp_noise",
    "transform/cloudflare_worker_resource",
    "transform/normalize_mcp_transport",
    "syslog:",
    "otlphttp/loki:",
    "otlp/tempo:",
    "otlphttp/honeycomb",
    "otlphttp/victoriametrics_hevy",
    "otlphttp/victoriametrics_hevy_usage",
    "filter/hevy_metrics",
    "transform/hevy_metrics_cardinality",
    "transform/hevy_usage_resource_cardinality",
    "routing/hevy_usage:",
    "routing/hevy_usage_node:",
    "span_metrics/user_activity:",
    "span_metrics/tool_usage:",
    "span_metrics/worker_requests:",
    "resource/router:",
    "traces:\n      receivers: [otlp]",
    "logs:\n      receivers: [syslog, otlp]",
    "metrics/hevy_victoriametrics:\n      receivers: [otlp]",
    "metrics/hevy_usage:\n      receivers: [span_metrics/user_activity, span_metrics/tool_usage, span_metrics/worker_requests]",
    "traces/hevy_usage_source:\n      receivers: [otlp]",
    "traces/hevy_usage_node_source:\n      receivers: [otlp]",
    "traces/hevy_user_activity:\n      receivers: [routing/hevy_usage, routing/hevy_usage_node]",
    "traces/hevy_tool_usage:\n      receivers: [routing/hevy_usage, routing/hevy_usage_node]",
    "traces/hevy_worker_requests:\n      receivers: [routing/hevy_usage]",
    "prometheus:",
)
missing = [item for item in required if item not in text]
if missing:
    raise SystemExit(f"missing required Collector configuration: {missing}")

retired_exporters = "clickhouse|" + "tiny" + "bird"
if re.search(retired_exporters, text, re.IGNORECASE):
    raise SystemExit("Collector configuration must not reference retired exporters")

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

if "exporters: [otlp/tempo, otlphttp/honeycomb]" not in body:
    raise SystemExit("traces exporters do not match the supported destinations")
source_route = (
    "traces/hevy_usage_source:\n"
    "      receivers: [otlp]\n"
    "      processors: [memory_limiter, transform/cloudflare_worker_resource, transform/normalize_mcp_transport, batch]\n"
    "      exporters: [routing/hevy_usage]"
)
if source_route not in text:
    raise SystemExit("Worker usage routing must retain its Cloudflare resource branch and transport normalization")
node_source_route = (
    "traces/hevy_usage_node_source:\n"
    "      receivers: [otlp]\n"
    "      processors: [memory_limiter, transform/normalize_mcp_transport, batch]\n"
    "      exporters: [routing/hevy_usage_node]"
)
if node_source_route not in text:
    raise SystemExit("Node usage routing must normalize transport before span metrics")
worker_route_start = text.find("  routing/hevy_usage:\n")
node_route_start = text.find("  routing/hevy_usage_node:\n", worker_route_start)
if worker_route_start == -1 or node_route_start == -1:
    raise SystemExit("Worker and Node usage routing connectors are required")
if "mcp.transport" in text[worker_route_start:node_route_start]:
    raise SystemExit("Worker usage routing must not match Node stdio transport")
node_route_end = text.find("  span_metrics/user_activity:\n", node_route_start)
node_route = text[node_route_start:node_route_end]
for required_node_condition in (
    'resource.attributes["service.name"] == "hevy-mcp"',
    'span.attributes["mcp.transport"] == "stdio"',
    'span.attributes["user.hash"] != nil',
    'span.attributes["mcp.operation.kind"] == "tool"',
):
    if required_node_condition not in node_route:
        raise SystemExit(f"Node usage routing condition is missing: {required_node_condition}")
if "SPAN_KIND_SERVER" in node_route:
    raise SystemExit("Node usage routing must not feed the Worker request profile")
node_route_lines = [line.strip() for line in node_route.split('\n') if line.strip()]
current_condition_has_user_hash = False
current_condition_has_operation_kind = False
for i, line in enumerate(node_route_lines):
    if 'condition:' in line:
        current_condition_has_user_hash = False
        current_condition_has_operation_kind = False
        condition_block = '\n'.join(node_route_lines[i:min(i+15, len(node_route_lines))])
        if '"user.hash"' in condition_block or "'user.hash'" in condition_block:
            current_condition_has_user_hash = True
        if '"mcp.operation.kind"' in condition_block or "'mcp.operation.kind'" in condition_block:
            current_condition_has_operation_kind = True
    if 'pipelines:' in line:
        if current_condition_has_user_hash and 'mcp.operation.kind' not in node_route_lines[max(0, i-15):i]:
            if 'hevy_user_activity' not in line:
                raise SystemExit("Node user-activity route must target traces/hevy_user_activity")
            if 'hevy_worker_requests' in line:
                raise SystemExit("Node user-activity route must not target traces/hevy_worker_requests")
        if current_condition_has_operation_kind and 'user.hash' not in node_route_lines[max(0, i-15):i]:
            if 'hevy_tool_usage' not in line:
                raise SystemExit("Node tool-usage route must target traces/hevy_tool_usage")
            if 'hevy_worker_requests' in line:
                raise SystemExit("Node tool-usage route must not target traces/hevy_worker_requests")
if "metrics/hevy_victoriametrics:" not in text:
    raise SystemExit("Hevy VictoriaMetrics metrics pipeline is missing")
if "exporters: [otlphttp/victoriametrics_hevy]" not in text:
    raise SystemExit("Hevy metrics must use the VictoriaMetrics exporter")
if "exporters: [otlphttp/victoriametrics_hevy_usage]" not in text:
    raise SystemExit("Hevy usage metrics must use the usage VictoriaMetrics exporter")

metrics_pipeline_start = text.find("    metrics/hevy_victoriametrics:\n", service_start)
metrics_pipeline_end = text.find("  telemetry:\n", metrics_pipeline_start)
if metrics_pipeline_start == -1 or metrics_pipeline_end == -1:
    raise SystemExit("Hevy metrics pipeline is missing")
metrics_pipeline = text[metrics_pipeline_start:metrics_pipeline_end]
processors_match = re.search(r"^      processors: \[(.*?)\]$", metrics_pipeline, re.MULTILINE)
if processors_match is None:
    raise SystemExit("Hevy metrics processor list is missing")
processors = [item.strip() for item in processors_match.group(1).split(",")]
required_processors = ("memory_limiter", "filter/hevy_metrics", "transform/hevy_metrics_cardinality", "batch")
if any(processor not in processors for processor in required_processors):
    raise SystemExit("Hevy metrics processor list does not enforce cardinality protection")
positions = [processors.index(processor) for processor in required_processors]
if positions != sorted(positions):
    raise SystemExit("Hevy metrics processor order must retain cardinality protection before batch")

if re.search(r"Bearer\s+(?!\$\{OTEL_INGEST_BEARER_TOKEN\})[A-Za-z0-9._~-]{12,}", text):
    raise SystemExit("config contains a bearer token literal")
print("config structure and transform ordering are valid")
