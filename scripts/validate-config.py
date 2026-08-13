#!/usr/bin/env python3
"""Dependency-free structural checks for the release configuration."""
from __future__ import annotations

from pathlib import Path
import re
import sys


config = (
    Path(sys.argv[1])
    if len(sys.argv) == 2
    else Path(__file__).resolve().parents[1] / "config" / "collector.yaml"
)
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
    "filter/hevy_metrics_allowlist",
    "transform/hevy_metrics_dimensions",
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
    "      processors: [memory_limiter, transform/normalize_mcp_transport, transform/cloudflare_worker_resource, batch]\n"
    "      exporters: [routing/hevy_usage]"
)
if source_route not in text:
    raise SystemExit("Worker usage routing must normalize transport before the guarded Cloudflare resource transform")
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
worker_route = text[worker_route_start:node_route_start]
if worker_route.count('span.attributes["mcp.transport"] != "stdio"') != 3:
    raise SystemExit("Worker usage routing must exclude Node stdio spans from every profile")
node_route_end = text.find("  span_metrics/user_activity:\n", node_route_start)
node_route = text[node_route_start:node_route_end]


def validate_node_route_entries(route: str) -> None:
    entries = []
    current = []
    for line in route.splitlines():
        if line.startswith("      - condition:"):
            if current:
                entries.append("\n".join(current))
            current = [line]
        elif current:
            current.append(line)
    if current:
        entries.append("\n".join(current))
    if len(entries) != 2:
        raise SystemExit("Node usage routing must contain exactly two table entries")

    seen = set()
    for entry in entries:
        if 'resource.attributes["service.name"] == "hevy-mcp"' not in entry:
            raise SystemExit("Every Node usage route must require the hevy-mcp service")
        if 'span.attributes["mcp.transport"] == "stdio"' not in entry:
            raise SystemExit("Every Node usage route must require stdio transport")
        pipeline_match = re.search(r"^        pipelines: \[(.*?)\]$", entry, re.MULTILINE)
        if pipeline_match is None:
            raise SystemExit("Every Node usage route must declare one destination")
        destinations = [item.strip() for item in pipeline_match.group(1).split(",") if item.strip()]
        if len(destinations) != 1:
            raise SystemExit("Every Node usage route must declare exactly one destination")
        if "traces/hevy_worker_requests" in destinations:
            raise SystemExit("Node usage routes must not target Worker requests")
        has_user_hash = 'span.attributes["user.hash"] != nil' in entry
        has_operation_kind = 'span.attributes["mcp.operation.kind"] == "tool"' in entry
        if has_user_hash == has_operation_kind:
            raise SystemExit("Node usage route predicates must identify one usage profile")
        if has_user_hash:
            required_categories = (
                'span.attributes["mcp.span.category"] == "tool"',
                'span.attributes["mcp.span.category"] == "discovery"',
                'span.attributes["mcp.span.category"] == "prompt"',
                'span.attributes["mcp.span.category"] == "resource"',
            )
            if any(category not in entry for category in required_categories):
                raise SystemExit("Node user-activity route categories are incomplete")
            if destinations != ["traces/hevy_user_activity"]:
                raise SystemExit("Node user-activity route must target traces/hevy_user_activity")
            seen.add("user_activity")
        else:
            required_categories = (
                'span.attributes["mcp.span.category"] == "tool"',
                'span.attributes["mcp.span.category"] == "discovery"',
            )
            if any(category not in entry for category in required_categories):
                raise SystemExit("Node tool-usage route categories are incomplete")
            if destinations != ["traces/hevy_tool_usage"]:
                raise SystemExit("Node tool-usage route must target traces/hevy_tool_usage")
            seen.add("tool_usage")
    if seen != {"user_activity", "tool_usage"}:
        raise SystemExit("Node usage routing must define user activity and tool usage entries")


validate_node_route_entries(node_route)
transform_start = text.find("  transform/cloudflare_worker_resource:\n")
transform_end = text.find("  transform/normalize_mcp_transport:\n", transform_start)
transform_block = text[transform_start:transform_end]
if transform_start == -1 or transform_end == -1 or transform_block.count('span.attributes["mcp.transport"] != "stdio"') != 2:
    raise SystemExit("Cloudflare resource transform must exclude stdio spans")
normalizer_start = text.find("  transform/normalize_mcp_transport:\n")
normalizer_end = text.find("\n  memory_limiter:\n", normalizer_start)
normalizer_block = text[normalizer_start:normalizer_end]
required_normalizer_statements = (
    'set(span.attributes["mcp.transport"], "stdio") where span.attributes["mcp.transport"] == "stdio"',
    'set(span.attributes["mcp.transport"], "unknown") where span.attributes["mcp.transport"] == nil',
    'set(span.attributes["mcp.transport"], "unknown") where span.attributes["mcp.transport"] != nil and span.attributes["mcp.transport"] != "stdio"',
)
if normalizer_start == -1 or normalizer_end == -1 or any(statement not in normalizer_block for statement in required_normalizer_statements):
    raise SystemExit("mcp.transport normalization must be bounded to stdio or unknown")
if "metrics/hevy_victoriametrics:" not in text:
    raise SystemExit("Hevy VictoriaMetrics metrics pipeline is missing")
if "exporters: [otlphttp/victoriametrics_hevy]" not in text:
    raise SystemExit("Hevy metrics must use the VictoriaMetrics exporter")
if "exporters: [otlphttp/victoriametrics_hevy_usage]" not in text:
    raise SystemExit("Hevy usage metrics must use the usage VictoriaMetrics exporter")

allowlist_start = text.find("  filter/hevy_metrics_allowlist:\n")
allowlist_end = text.find("  transform/hevy_metrics_dimensions:\n", allowlist_start)
if allowlist_start == -1 or allowlist_end == -1:
    raise SystemExit("Hevy metrics allowlist is missing")
allowlist_block = text[allowlist_start:allowlist_end]
allowed_metrics = (
    'name != "hevy.api.calls"',
    'name != "mcp.tool.invocations"',
    'name != "mcp.tool.outcomes"',
    'name != "mcp.tool.errors"',
    'name != "mcp.stdio.parse_errors"',
)
if any(condition not in allowlist_block for condition in allowed_metrics):
    raise SystemExit("Hevy metrics allowlist must retain only bounded counters and errors")

dimensions_start = allowlist_end
dimensions_end = text.find("  transform/hevy_usage_resource_cardinality:\n", dimensions_start)
if dimensions_end == -1:
    raise SystemExit("Hevy metrics dimension transform is missing")
dimensions_block = text[dimensions_start:dimensions_end]
for statement in (
    'keep_keys(resource.attributes, ["service.name"])',
    'keep_keys(attributes, ["tool_name", "hevy.feature", "mcp.tool.operation", "outcome", "status_code"])',
):
    if statement not in dimensions_block:
        raise SystemExit("Hevy metrics dimensions are not restricted to the approved allowlist")

metrics_pipeline_start = text.find("    metrics/hevy_victoriametrics:\n", service_start)
metrics_pipeline_end = text.find("  telemetry:\n", metrics_pipeline_start)
if metrics_pipeline_start == -1 or metrics_pipeline_end == -1:
    raise SystemExit("Hevy metrics pipeline is missing")
metrics_pipeline = text[metrics_pipeline_start:metrics_pipeline_end]
processors_match = re.search(r"^      processors: \[(.*?)\]$", metrics_pipeline, re.MULTILINE)
if processors_match is None:
    raise SystemExit("Hevy metrics processor list is missing")
processors = [item.strip() for item in processors_match.group(1).split(",")]
required_processors = (
    "memory_limiter",
    "filter/hevy_metrics",
    "filter/hevy_metrics_allowlist",
    "transform/hevy_metrics_dimensions",
    "batch",
)
if any(processor not in processors for processor in required_processors):
    raise SystemExit("Hevy metrics processor list does not enforce the reduced metric contract")
positions = [processors.index(processor) for processor in required_processors]
if positions != sorted(positions):
    raise SystemExit("Hevy metrics processor order must apply the reduced metric contract before batch")

if re.search(r"Bearer\s+(?!\$\{OTEL_INGEST_BEARER_TOKEN\})[A-Za-z0-9._~-]{12,}", text):
    raise SystemExit("config contains a bearer token literal")
print("config structure and transform ordering are valid")
