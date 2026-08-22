#!/usr/bin/env python3
"""Repository-level release checks using only Python's standard library."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class RepositoryTests(unittest.TestCase):
    def test_config_structure_and_transform_behavior(self) -> None:
        config = (ROOT / "config/collector.yaml").read_text()
        for required in (
            'token: "${OTEL_INGEST_BEARER_TOKEN}"',
            "file_storage/tempo:",
            "file_storage/honeycomb:",
            "file_storage/victoriametrics_usage:",
            "authenticator: bearertokenauth",
            "syslog:",
            "otlphttp/loki:",
            "otlp/tempo:",
            "otlphttp/victoriametrics_hevy",
            "otlphttp/victoriametrics_hevy_usage",
            "filter/hevy_metrics",
            "filter/hevy_metrics_allowlist",
            "transform/hevy_metrics_dimensions",
            "transform/hevy_usage_resource_cardinality",
            "transform/hevy_api_usage_trim",
            "file/hevy_api_usage:",
            "traces/hevy_api_usage:",
            'span.attributes["hevy.api_key_hash"] != nil',
            "pipelines: [traces/hevy_api_usage]",
            "exporters: [file/hevy_api_usage]",
            "routing/hevy_usage:",
            "routing/hevy_usage_node:",
            "span_metrics/user_activity:",
            "span_metrics/tool_usage:",
            "span_metrics/worker_requests:",
            "metrics/hevy_victoriametrics:",
            "metrics/hevy_usage:",
            "traces/hevy_usage_source:",
            "traces/hevy_usage_node_source:",
            "traces/hevy_user_activity:",
            "traces/hevy_tool_usage:",
            "traces/hevy_worker_requests:",
            "resource/router:",
            "prometheus:",
            'set(resource.attributes["service.version"]',
            'set(resource.attributes["service.name"], "hevy-worker")',
            "exporters: [otlp/tempo, otlphttp/honeycomb]",
            "processors: [memory_limiter, transform/normalize_mcp_transport, transform/cloudflare_worker_resource, batch]",
            "processors: [memory_limiter, transform/normalize_mcp_transport, batch]",
            "transform/normalize_mcp_transport",
            "exporters: [routing/hevy_usage]",
            "exporters: [routing/hevy_usage_node]",
            "receivers: [routing/hevy_usage, routing/hevy_usage_node]",
            'span.attributes["mcp.transport"] == "stdio"',
            "exporters: [otlphttp/loki]",
            "exporters: [otlphttp/victoriametrics_hevy]",
            "exporters: [otlphttp/victoriametrics_hevy_usage]",
            'metrics_endpoint: ${OTEL_HEVY_USAGE_VM_METRICS_ENDPOINT}',
            "receivers: [span_metrics/user_activity, span_metrics/tool_usage, span_metrics/worker_requests]",
            "default: unknown",
            'context: datapoint',
            'name != "hevy.api.calls" and name != "mcp.tool.invocations" and name != "mcp.tool.outcomes" and name != "mcp.tool.errors" and name != "mcp.stdio.parse_errors"',
            'keep_keys(resource.attributes, ["service.name"])',
            'keep_keys(attributes, ["tool_name", "hevy.feature", "mcp.tool.operation", "outcome", "status_code"])',
        ):
            self.assertIn(required, config)

    def test_api_usage_events_are_independent_and_bounded(self) -> None:
        config = (ROOT / "config/collector.yaml").read_text()
        worker_start = config.index("  routing/hevy_usage:\n")
        node_start = config.index("  routing/hevy_usage_node:\n", worker_start)
        worker_route = config[worker_start:node_start]
        entries = worker_route.split("- condition:")[1:]
        api_entries = [entry for entry in entries if 'span.attributes["hevy.api_key_hash"] != nil' in entry]
        self.assertEqual(len(api_entries), 1)
        api_entry = api_entries[0]
        for required in (
            'resource.attributes["cloud.provider"] == "cloudflare"',
            "SPAN_KIND_SERVER",
            "pipelines: [traces/hevy_api_usage]",
        ):
            self.assertIn(required, api_entry)
        self.assertNotIn('span.attributes["mcp.transport"]', api_entry)
        for entry in entries:
            self.assertNotIn("traces/hevy_api_usage", entry.replace(api_entry, ""))

        api_pipeline = config[
            config.index("    traces/hevy_api_usage:"):config.index("    logs:")
        ]
        self.assertIn("receivers: [routing/hevy_usage]", api_pipeline)
        self.assertIn(
            "processors: [memory_limiter, transform/hevy_api_usage_trim, batch]",
            api_pipeline,
        )
        self.assertIn("exporters: [file/hevy_api_usage]", api_pipeline)
        self.assertNotIn("span_metrics/", api_pipeline)
        self.assertNotIn("otlp/", api_pipeline)

        file_start = config.index("  file/hevy_api_usage:\n")
        file_block = config[file_start:config.index("\nservice:", file_start)]
        self.assertIn("path: /var/lib/otelcol-contrib/api_usage/api_usage.json.zst", file_block)
        self.assertIn("compression: zstd", file_block)
        self.assertIn("create_directory: true", file_block)
        self.assertIn("max_megabytes: 100", file_block)
        self.assertIn("max_days: 90", file_block)
        self.assertNotIn("sending_queue", file_block)
        self.assertNotIn("storage:", file_block)

        # API-key identities never become VictoriaMetrics dimensions.
        self.assertNotIn("hevy.api_key_hash", config[config.index("  span_metrics/user_activity:"):config.index("\nexporters:\n")])

    def test_updater_rejects_api_usage_route_and_sink_removal(self) -> None:
        config = (ROOT / "config/collector.yaml").read_text()
        worker_route_start = config.index("  routing/hevy_usage:\n")
        node_start = config.index("  routing/hevy_usage_node:\n", worker_route_start)
        worker_route = config[worker_route_start:node_start]
        api_index = worker_route.index('span.attributes["hevy.api_key_hash"] != nil')
        entry_start = worker_route.rindex("      - condition:", 0, api_index)
        api_entry = worker_route[entry_start:]
        no_route = config[:worker_route_start] + worker_route[:entry_start] + config[node_start:]
        no_sink = config.replace(
            "exporters: [file/hevy_api_usage]",
            "exporters: [span_metrics/worker_requests]",
            1,
        )
        for mutated, expected in (
            (no_route, "Worker usage routing must route authenticated API-key spans"),
            (no_sink, "API-key usage pipeline must trim fields and export to the file sink"),
        ):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                candidate = root / "collector.yaml"
                candidate.write_text(mutated)
                updater = (ROOT / "scripts/hevy-otel-collector-update").read_text()
                marker = 'python3 - "$candidate_config" "$bundle_kind" <<\'PY\'\n'
                start = updater.index(marker) + len(marker)
                end = updater.index("\nPY\n", start)
                policy = root / "policy.py"
                policy.write_text(updater[start:end])
                policy_result = subprocess.run(
                    ["python3", str(policy), str(candidate), "current"],
                    cwd=ROOT,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                self.assertNotEqual(policy_result.returncode, 0)
                self.assertIn(expected, policy_result.stderr)

    def test_node_stdio_usage_is_separate_and_has_no_worker_location_route(self) -> None:
        config = (ROOT / "config/collector.yaml").read_text()
        worker_start = config.index("  routing/hevy_usage:\n")
        node_start = config.index("  routing/hevy_usage_node:\n", worker_start)
        node_end = config.index("  span_metrics/user_activity:\n", node_start)
        worker_route = config[worker_start:node_start]
        node_route = config[node_start:node_end]
        self.assertEqual(worker_route.count('span.attributes["mcp.transport"] != "stdio"'), 3)
        for required in (
            'resource.attributes["service.name"] == "hevy-mcp"',
            'span.attributes["mcp.transport"] == "stdio"',
            'span.attributes["user.hash"] != nil',
            'span.attributes["mcp.operation.kind"] == "tool"',
        ):
            self.assertIn(required, node_route)
        self.assertNotIn("SPAN_KIND_SERVER", node_route)

        node_source = config[config.index("    traces/hevy_usage_node_source:"):config.index("    traces/hevy_user_activity:")]
        self.assertIn("processors: [memory_limiter, transform/normalize_mcp_transport, batch]", node_source)
        self.assertNotIn("transform/cloudflare_worker_resource", node_source)
        worker_source = config[config.index("    traces/hevy_usage_source:"):config.index("    traces/hevy_usage_node_source:")]
        self.assertIn("processors: [memory_limiter, transform/normalize_mcp_transport, transform/cloudflare_worker_resource, batch]", worker_source)
        worker_requests = config[config.index("    traces/hevy_worker_requests:"):config.index("    logs:")]
        self.assertIn("receivers: [routing/hevy_usage]", worker_requests)
        self.assertNotIn("routing/hevy_usage_node", worker_requests)

        for entry in node_route.split("- condition:")[1:]:
            has_user_hash = "user.hash" in entry
            has_operation_kind = "mcp.operation.kind" in entry
            if has_user_hash and not has_operation_kind:
                self.assertIn("traces/hevy_user_activity", entry)
                self.assertNotIn("traces/hevy_worker_requests", entry)
            elif has_operation_kind and not has_user_hash:
                self.assertIn("traces/hevy_tool_usage", entry)
                self.assertNotIn("traces/hevy_worker_requests", entry)

    def test_node_usage_dimensions_are_bounded_without_locality_defaults(self) -> None:
        config = (ROOT / "config/collector.yaml").read_text()
        user_start = config.index("  span_metrics/user_activity:\n")
        tool_start = config.index("  span_metrics/tool_usage:\n", user_start)
        worker_start = config.index("  span_metrics/worker_requests:\n", tool_start)
        user_profile = config[user_start:tool_start]
        tool_profile = config[tool_start:worker_start]
        worker_profile = config[worker_start:config.index("\nexporters:\n", worker_start)]
        for profile in (user_profile, tool_profile):
            self.assertIn("- name: mcp.transport\n        default: unknown", profile)
            self.assertIn("- name: cloud.provider\n        default: local", profile)
            self.assertIn("aggregation_temporality: AGGREGATION_TEMPORALITY_CUMULATIVE", profile)
        self.assertNotIn("mcp.transport", worker_profile)
        for profile in (user_profile, tool_profile):
            self.assertIn("geo.locality.name", profile)
            self.assertNotIn("geo.locality.name\n        default:", profile)

        transform_start = config.index("  transform/normalize_mcp_transport:\n")
        transform_end = config.index("\nconnectors:\n", transform_start)
        transform_block = config[transform_start:transform_end]
        self.assertIn('set(span.attributes["mcp.transport"], "stdio") where span.attributes["mcp.transport"] == "stdio"', transform_block)
        self.assertIn('set(span.attributes["mcp.transport"], "unknown") where span.attributes["mcp.transport"] == nil', transform_block)
        self.assertIn('set(span.attributes["mcp.transport"], "unknown") where span.attributes["mcp.transport"] != nil and span.attributes["mcp.transport"] != "stdio"', transform_block)
        cloudflare_start = config.index("  transform/cloudflare_worker_resource:\n")
        cloudflare_block = config[cloudflare_start:transform_start]
        self.assertEqual(cloudflare_block.count('span.attributes["mcp.transport"] != "stdio"'), 2)

    def test_node_route_validators_reject_swapped_and_worker_destinations(self) -> None:
        config = (ROOT / "config/collector.yaml").read_text()
        node_start = config.index("  routing/hevy_usage_node:\n")
        node_end = config.index("  span_metrics/user_activity:\n", node_start)
        node_route = config[node_start:node_end]
        swapped_node_route = (
            node_route.replace(
                "pipelines: [traces/hevy_user_activity]",
                "pipelines: [traces/__swapped_user_activity__]",
                1,
            )
            .replace(
                "pipelines: [traces/hevy_tool_usage]",
                "pipelines: [traces/hevy_user_activity]",
                1,
            )
            .replace(
                "pipelines: [traces/__swapped_user_activity__]",
                "pipelines: [traces/hevy_tool_usage]",
                1,
            )
        )
        worker_node_route = node_route.replace(
            "pipelines: [traces/hevy_user_activity]",
            "pipelines: [traces/hevy_worker_requests]",
            1,
        )
        swapped = config[:node_start] + swapped_node_route + config[node_end:]
        worker_destination = config[:node_start] + worker_node_route + config[node_end:]
        for mutated, expected in (
            (swapped, "Node user-activity route must target"),
            (worker_destination, "Node usage routes must not target Worker requests"),
        ):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                candidate = root / "collector.yaml"
                candidate.write_text(mutated)
                updater = (ROOT / "scripts/hevy-otel-collector-update").read_text()
                marker = 'python3 - "$candidate_config" "$bundle_kind" <<\'PY\'\n'
                start = updater.index(marker) + len(marker)
                end = updater.index("\nPY\n", start)
                policy = root / "policy.py"
                policy.write_text(updater[start:end])
                policy_result = subprocess.run(
                    ["python3", str(policy), str(candidate), "current"],
                    cwd=ROOT,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                self.assertNotEqual(policy_result.returncode, 0)
                self.assertIn(expected, policy_result.stderr)

    def test_retired_exporters_have_no_pipeline_references(self) -> None:
        config = (ROOT / "config/collector.yaml").read_text().lower()
        self.assertNotIn("clickhouse", config)
        self.assertNotIn("tiny" + "bird", config)

    def test_removed_exporter_has_no_distribution_references(self) -> None:
        forbidden = "tiny" + "bird"
        sources = (
            ROOT / "README.md",
            ROOT / "config",
            ROOT / "docs",
            ROOT / "scripts",
            ROOT / ".github" / "workflows",
        )
        for source in sources:
            paths = (source,) if source.is_file() else source.rglob("*")
            for path in paths:
                if path.is_file() and "__pycache__" not in path.parts:
                    self.assertNotIn(forbidden, path.read_text().lower(), path)

    def test_no_secret_literals(self) -> None:
        ignored = {".git", "dist", "__pycache__"}
        for path in ROOT.rglob("*"):
            if not path.is_file() or any(part in ignored for part in path.parts):
                continue
            text = path.read_text(errors="ignore")
            # CI deliberately uses recognisable non-production values.
            scanned = re.sub(r"synthetic-[A-Za-z0-9_-]+", "", text)
            self.assertNotRegex(
                scanned,
                re.compile(r"Bearer\s+(?!\$\{OTEL_INGEST_BEARER_TOKEN\})[A-Za-z0-9._~-]{24,}"),
                path.relative_to(ROOT).as_posix(),
            )
            self.assertNotRegex(
                scanned,
                re.compile(r"(?:api[_-]?key|token|secret)\s*[:=]\s*['\"]?[A-Za-z0-9_-]{24,}", re.I),
                path.relative_to(ROOT).as_posix(),
            )

    def test_shell_scripts_parse(self) -> None:
        for script in sorted((ROOT / "scripts").iterdir()):
            if script.suffix == ".sh" or script.name.startswith("hevy-otel-"):
                result = subprocess.run(["bash", "-n", script], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_updaters_download_every_checksum_entry(self) -> None:
        for name in ("hevy-otel-gateway-update", "hevy-otel-collector-update"):
            script = (ROOT / "scripts" / name).read_text()
            self.assertIn('"$base_url/manifest.json"', script, name)
            self.assertIn("sha256sum --check --status SHA256SUMS", script, name)
            self.assertIn("standalone manifest does not match the archived manifest", script, name)

    def test_collector_updater_enforces_observability_destinations(self) -> None:
        updater = (ROOT / "scripts/hevy-otel-collector-update").read_text()
        self.assertIn("refusing collector bundle that references a retired exporter", updater)
        self.assertIn("required Tempo/Loki/Hevy metrics pipeline roles are missing", updater)
        self.assertIn('readonly UPDATER_CONTRACT_ID="hevy-otel-collector-updater-v1"', updater)
        self.assertIn('readonly RELEASE_CONTRACT_ID="hevy-observability-v1"', updater)
        self.assertIn("bundled_updater=", updater)
        self.assertIn("HEVY_OTEL_UPDATER_REEXEC", updater)
        self.assertIn("restore_updater", updater)
        self.assertIn("required_processors", updater)
        self.assertIn("filter/hevy_metrics_allowlist", updater)
        self.assertIn("transform/hevy_metrics_dimensions", updater)
        self.assertIn("reduced metric contract", updater)
        self.assertIn("otlphttp/victoriametrics_hevy", updater)
        self.assertIn("otlphttp/victoriametrics_hevy_usage", updater)
        self.assertIn("OTEL_HEVY_VM_METRICS_ENDPOINT", updater)
        self.assertIn("OTEL_HEVY_USAGE_VM_METRICS_ENDPOINT", updater)
        self.assertIn("transform/hevy_usage_resource_cardinality", updater)
        self.assertIn("routing/hevy_usage_node", updater)
        self.assertIn("transform/normalize_mcp_transport", updater)
        self.assertIn('span.attributes["mcp.transport"] == "stdio"', updater)
        self.assertIn('span.attributes["mcp.transport"] != "stdio"', updater)
        self.assertIn("Node usage routing must contain exactly two table entries", updater)
        self.assertIn("Node user-activity route must target traces/hevy_user_activity", updater)
        self.assertIn("Node tool-usage route must target traces/hevy_tool_usage", updater)
        self.assertIn("Hevy usage routing and span-metrics pipeline roles are missing", updater)

    def test_collector_updater_accepts_legacy_bundles_for_rollback(self) -> None:
        updater = (ROOT / "scripts/hevy-otel-collector-update").read_text()
        self.assertIn('expected = {', updater)
        self.assertIn('current = expected | {"scripts/hevy-otel-collector-update"}', updater)
        self.assertIn("has_bundled_updater", updater)
        self.assertIn("release manifest declares an updater that is missing from the archive", updater)
        self.assertIn("Bundles produced before the updater payload was introduced remain", (ROOT / "docs/rollback.md").read_text())

    def test_collector_updater_self_update_rolls_back_both_files(self) -> None:
        updater = (ROOT / "scripts/hevy-otel-collector-update").read_text()
        for required in (
            'updater_backup="$BACKUP_ROOT/hevy-otel-collector-update.',
            'export HEVY_OTEL_UPDATER_BACKUP=',
            'export HEVY_OTEL_UPDATER_CHANGED=',
            'restore_updater || true',
            'activation_succeeded=true',
        ):
            self.assertIn(required, updater)

    def test_retained_release_can_be_reactivated_only_when_unchanged(self) -> None:
        updater = (ROOT / "scripts/hevy-otel-collector-update").read_text()
        self.assertIn("re-activating retained release", updater)
        self.assertIn("existing release differs from the verified immutable release", updater)
        self.assertNotIn("refusing to overwrite existing release directory", updater)

    def test_new_release_is_assembled_then_atomically_renamed(self) -> None:
        updater = (ROOT / "scripts/hevy-otel-collector-update").read_text()
        self.assertIn('assembled_release="$stage/release"', updater)
        self.assertIn('install -o root -g root -m 0644 "$candidate_config" "$assembled_release/config.yaml"', updater)
        self.assertIn('install -o root -g root -m 0644 "$stage/unpacked/manifest.json" "$assembled_release/manifest.json"', updater)
        self.assertIn('install -o root -g root -m 0755 "$bundled_updater" "$assembled_release/updater"', updater)
        self.assertIn('mv -T -- "$assembled_release" "$release_dir"', updater)
        self.assertNotIn('mkdir "$release_dir"', updater)

    def test_docs_assign_command_enforcement_to_os_wrappers(self) -> None:
        docs = (ROOT / "docs/tailscale-prerequisites.md").read_text()
        for required in (
            "They do **not** restrict the SSH command",
            "does not consult OpenSSH `authorized_keys` forced-command",
            "hevy-otel-gateway-shell",
            "<shell> -c <command>",
            "--version",
            "--sha256",
            "CT 124",
            "sudo -n",
            "pinned deployment key",
            "hevy-otel-collector-shell",
            "SSH_ORIGINAL_COMMAND",
            "authorized_keys",
            'command="/usr/local/sbin/hevy-otel-collector-shell"',
            "no-agent-forwarding",
            "no-port-forwarding",
            "no-X11-forwarding",
            "no-pty",
        ):
            self.assertIn(required, docs)

    def test_gateway_login_shell_restricts_tailscale_ssh_commands(self) -> None:
        wrapper = (ROOT / "scripts/hevy-otel-gateway-shell").read_text()
        for required in (
            "SSH_TTY",
            "$# != 2",
            "$1 != -c",
            "original_command=$2",
            "interactive and PTY sessions are not permitted",
            "hevy-otel-gateway-update",
            'exec "$GATEWAY_UPDATER" --version',
            "command is not permitted",
        ):
            self.assertIn(required, wrapper)

    def test_gateway_login_shell_rejects_non_tailscale_invocations(self) -> None:
        shell = ROOT / "scripts/hevy-otel-gateway-shell"
        for invocation in ([], ["-c", ""], ["-c", "id"], ["unexpected"]):
            result = subprocess.run(
                ["bash", shell, *invocation], cwd=ROOT, text=True,
                capture_output=True, check=False,
            )
            self.assertEqual(result.returncode, 126, invocation)

    def test_gateway_login_shell_uses_tailscale_dash_c_contract(self) -> None:
        docs = (ROOT / "docs/tailscale-prerequisites.md").read_text()
        self.assertIn("<shell> -c <command>", docs)
        self.assertIn("mode `0755`", docs)

    def test_collector_forced_command_wrapper_has_exact_contract(self) -> None:
        wrapper = (ROOT / "scripts/hevy-otel-collector-shell").read_text()
        for required in (
            "SSH_ORIGINAL_COMMAND",
            "SSH_TTY",
            "original_command=${SSH_ORIGINAL_COMMAND:-}",
            "interactive, PTY, and empty-command sessions are not permitted",
            "hevy-otel-collector-update",
            'exec "$SUDO" -n "$COLLECTOR_UPDATER" --version',
            "command is not permitted",
        ):
            self.assertIn(required, wrapper)
        self.assertNotIn("eval ", wrapper)

    def test_collector_forced_command_wrapper_rejects_invalid_sessions(self) -> None:
        shell = ROOT / "scripts/hevy-otel-collector-shell"
        valid = (
            "/usr/local/sbin/hevy-otel-collector-update --version 1.2.3 "
            f"--sha256 {'a' * 64}"
        )
        base_env = os.environ.copy()
        base_env.pop("SSH_TTY", None)
        cases = (None, "", "id", valid.replace("1.2.3", "1.2"))
        for command in cases:
            env = base_env.copy()
            if command is None:
                env.pop("SSH_ORIGINAL_COMMAND", None)
            else:
                env["SSH_ORIGINAL_COMMAND"] = command
            result = subprocess.run(
                ["bash", shell], cwd=ROOT, env=env,
                text=True, capture_output=True, check=False,
            )
            self.assertEqual(result.returncode, 126, command)

        pty_env = base_env.copy()
        pty_env["SSH_ORIGINAL_COMMAND"] = valid
        pty_env["SSH_TTY"] = "/dev/pts/7"
        result = subprocess.run(
            ["bash", shell], cwd=ROOT, env=pty_env,
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 126)

    def test_collector_forced_command_wrapper_accepts_without_real_updater(self) -> None:
        source = (ROOT / "scripts/hevy-otel-collector-shell").read_text()
        with tempfile.TemporaryDirectory() as temporary:
            temporary_root = Path(temporary)
            capture = temporary_root / "arguments"
            updater = temporary_root / "collector-update-stub"
            sudo = temporary_root / "sudo-stub"
            updater.write_text(
                "#!/usr/bin/env bash\n"
                "printf '%s\\n' \"$@\" > \"$CAPTURE\"\n"
            )
            updater.chmod(0o755)
            sudo.write_text(
                "#!/usr/bin/env bash\n"
                "[[ $1 == -n ]] && shift\n"
                "exec \"$@\"\n"
            )
            sudo.chmod(0o755)
            wrapper = temporary_root / "collector-shell"
            marker = 'readonly COLLECTOR_UPDATER="/usr/local/sbin/hevy-otel-collector-update"'
            self.assertEqual(source.count(marker), 1)
            wrapper.write_text(
                source.replace(marker, f'readonly COLLECTOR_UPDATER="{updater}"').replace(
                    'readonly SUDO="/usr/bin/sudo"',
                    f'readonly SUDO="{sudo}"',
                )
            )
            wrapper.chmod(0o755)

            checksum = "a" * 64
            env = os.environ.copy()
            env.pop("SSH_TTY", None)
            env["CAPTURE"] = str(capture)
            env["SSH_ORIGINAL_COMMAND"] = (
                "/usr/local/sbin/hevy-otel-collector-update --version 1.2.3 "
                f"--sha256 {checksum}"
            )
            result = subprocess.run(
                ["bash", wrapper], cwd=ROOT, env=env,
                text=True, capture_output=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                capture.read_text().splitlines(),
                ["--version", "1.2.3", "--sha256", checksum],
            )

    def test_deployment_shell_scripts_are_executable(self) -> None:
        for name in (
            "hevy-otel-gateway-shell",
            "hevy-otel-gateway-update",
            "hevy-otel-collector-update",
            "hevy-otel-collector-shell",
            "package-release.sh",
        ):
            mode = (ROOT / "scripts" / name).stat().st_mode
            self.assertTrue(mode & stat.S_IXUSR, name)

    def test_packaging_manifest_and_checksums(self) -> None:
        output = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, output)
        result = subprocess.run(
            ["bash", "scripts/package-release.sh", "--output", str(output)],
            cwd=ROOT, text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        version = (ROOT / "VERSION").read_text().strip()
        asset = output / f"hevy-otel-collector-{version}.tar.gz"
        manifest = json.loads((output / "manifest.json").read_text())
        self.assertEqual(manifest["bundle_version"], version)
        self.assertEqual(manifest["otelcol_contrib_version"], "0.156.0")
        self.assertEqual(manifest["schema_version"], 1)
        self.assertEqual(manifest["release_asset"], asset.name)
        source_commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
        ).strip()
        self.assertEqual(manifest["source_commit"], source_commit)
        self.assertEqual(
            manifest["config_sha256"],
            hashlib.sha256((ROOT / "config/collector.yaml").read_bytes()).hexdigest(),
        )
        updater_path = ROOT / "scripts/hevy-otel-collector-update"
        self.assertEqual(
            manifest["updater_sha256"],
            hashlib.sha256(updater_path.read_bytes()).hexdigest(),
        )
        self.assertEqual(manifest["collector_release_contract"], "hevy-observability-v1")
        self.assertEqual(manifest["collector_release_contract_version"], 1)
        self.assertEqual(manifest["updater_contract"], "hevy-otel-collector-updater-v1")
        self.assertEqual(manifest["updater_contract_version"], 1)
        self.assertEqual(manifest["updater_path"], "scripts/hevy-otel-collector-update")
        sums = (output / "SHA256SUMS").read_text()
        self.assertIn(hashlib.sha256(asset.read_bytes()).hexdigest(), sums)
        with tarfile.open(asset, "r:gz") as archive:
            self.assertEqual(
                sorted(archive.getnames()),
                ["config/collector.yaml", "manifest.json", "scripts/hevy-otel-collector-update"],
            )
            members = {member.name: member for member in archive.getmembers()}
            self.assertEqual(members["config/collector.yaml"].mode, 0o644)
            self.assertEqual(members["manifest.json"].mode, 0o644)
            self.assertEqual(members["scripts/hevy-otel-collector-update"].mode, 0o755)
            bundled = archive.extractfile("manifest.json")
            self.assertIsNotNone(bundled)
            self.assertEqual(json.load(bundled), manifest)
            bundled_updater = archive.extractfile("scripts/hevy-otel-collector-update")
            self.assertIsNotNone(bundled_updater)
            self.assertEqual(bundled_updater.read(), updater_path.read_bytes())
            config = archive.extractfile("config/collector.yaml")
            self.assertIsNotNone(config)
            self.assertNotIn("tiny" + "bird", config.read().decode().lower())
            config = archive.extractfile("config/collector.yaml")
            self.assertIsNotNone(config)
            packaged_config = config.read().decode().lower()
            self.assertNotIn("clickhouse", packaged_config)
            self.assertNotIn("tiny" + "bird", packaged_config)

    def test_self_updater_bootstraps_a_changed_installed_copy(self) -> None:
        source = (ROOT / "scripts/hevy-otel-collector-update").read_text()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            release_files = root / "release-files"
            release_files.mkdir()
            install_dir = root / "install"
            install_dir.mkdir()
            fake_bin = root / "bin"
            fake_bin.mkdir()
            release_root = root / "releases"
            backup_root = root / "backups"
            config_path = root / "active-config.yaml"
            install_path = install_dir / "hevy-otel-collector-update"

            def sandbox_script(script: str) -> str:
                replacements = {
                    'readonly RELEASE_ROOT="/var/lib/hevy-otel-collector/releases"':
                        f'readonly RELEASE_ROOT="{release_root}"',
                    'readonly CONFIG_PATH="/etc/otelcol-contrib/config.yaml"':
                        f'readonly CONFIG_PATH="{config_path}"',
                    'readonly BACKUP_ROOT="/var/lib/hevy-otel-collector/backups"':
                        f'readonly BACKUP_ROOT="{backup_root}"',
                    'readonly HEALTH_URL="http://127.0.0.1:13133/"':
                        'readonly HEALTH_URL="http://health.local/"',
                    'readonly INSTALL_PATH="/usr/local/sbin/hevy-otel-collector-update"':
                        f'readonly INSTALL_PATH="{install_path}"',
                    '[[ ${EUID:-$(id -u)} == 0 ]] || { echo "must run as root" >&2; exit 65; }':
                        ':',
                    'install -o root -g root': 'install',
                    'chown root:root "$updater_backup"': ':',
                    'chown root:root "$INSTALL_PATH"': ':',
                }
                for old, new in replacements.items():
                    self.assertIn(old, script)
                    script = script.replace(old, new)
                return script

            bundled = sandbox_script(source).encode()
            stale = bundled + b"\n# stale installed copy\n"
            install_path.write_bytes(stale)
            install_path.chmod(0o755)

            config = (ROOT / "config/collector.yaml").read_bytes()
            version = "9.9.9"
            asset_name = f"hevy-otel-collector-{version}.tar.gz"
            manifest = {
                "bundle_version": version,
                "collector_release_contract": "hevy-observability-v1",
                "collector_release_contract_version": 1,
                "config_sha256": hashlib.sha256(config).hexdigest(),
                "otelcol_contrib_version": "0.156.0",
                "release_asset": asset_name,
                "schema_version": 1,
                "source_commit": "fixture",
                "updater_contract": "hevy-otel-collector-updater-v1",
                "updater_contract_version": 1,
                "updater_path": "scripts/hevy-otel-collector-update",
                "updater_sha256": hashlib.sha256(bundled).hexdigest(),
            }
            manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
            archive = release_files / asset_name
            with tarfile.open(archive, "w:gz") as handle:
                for name, data, mode in (
                    ("config/collector.yaml", config, 0o644),
                    ("manifest.json", manifest_bytes, 0o644),
                    ("scripts/hevy-otel-collector-update", bundled, 0o755),
                ):
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    info.mode = mode
                    info.uid = info.gid = 0
                    info.uname = info.gname = "root"
                    handle.addfile(info, io.BytesIO(data))
            (release_files / "manifest.json").write_bytes(manifest_bytes)
            (release_files / "SHA256SUMS").write_text(
                f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {asset_name}\n"
                f"{hashlib.sha256(manifest_bytes).hexdigest()}  manifest.json\n"
            )

            (fake_bin / "curl").write_text(
                "#!/usr/bin/env python3\n"
                "import os, pathlib, sys\n"
                "args = sys.argv[1:]\n"
                "if '--output' in args:\n"
                "    output = pathlib.Path(args[args.index('--output') + 1])\n"
                "    name = args[-1].rsplit('/', 1)[-1]\n"
                "    output.write_bytes((pathlib.Path(os.environ['FIXTURE']) / name).read_bytes())\n"
            )
            (fake_bin / "curl").chmod(0o755)
            (fake_bin / "systemctl").write_text("#!/usr/bin/env bash\nexit 0\n")
            (fake_bin / "systemctl").chmod(0o755)
            (fake_bin / "od").write_text("#!/usr/bin/env bash\nprintf 'abcdef0123456789abcdef0123456789'\n")
            (fake_bin / "od").chmod(0o755)
            (fake_bin / "cmp").write_text("#!/usr/bin/env bash\nexec /usr/bin/cmp \"$@\"\n")
            (fake_bin / "cmp").chmod(0o755)

            env = os.environ.copy()
            env["PATH"] = f"{fake_bin}:{env['PATH']}"
            env["FIXTURE"] = str(release_files)
            for name in (
                "HEVY_OTEL_UPDATER_REEXEC",
                "HEVY_OTEL_UPDATE_LOCK_TOKEN",
                "HEVY_OTEL_UPDATER_BACKUP",
                "HEVY_OTEL_UPDATER_HAD_PREVIOUS",
                "HEVY_OTEL_UPDATER_CHANGED",
            ):
                env.pop(name, None)
            result = subprocess.run(
                [str(install_path), "--version", version, "--sha256", hashlib.sha256(archive.read_bytes()).hexdigest()],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(install_path.read_bytes(), bundled)
            self.assertTrue(config_path.is_symlink())
            self.assertEqual(config_path.resolve(), release_root / version / "config.yaml")
            self.assertTrue(list(backup_root.glob("hevy-otel-collector-update.*")))
            self.assertFalse((release_root / ".update-lock").exists())

    def test_workflow_splits_release_and_protected_promotion_permissions(self) -> None:
        workflow = (ROOT / ".github/workflows/release.yml").read_text()
        release, promotion = workflow.split("\n  promotion:\n", maxsplit=1)
        for expected in (
            "push:\n    branches: [main]",
            "concurrency:",
            "  release:\n",
            "permissions:\n      contents: write",
            "otel/opentelemetry-collector-contrib:0.156.0",
            "validate --config=/etc/otelcol-contrib/config.yaml",
            "Create or verify the exact immutable tag",
            "gh release download",
            'scripts/hevy-otel-collector-update',
            'manifest.get("collector_release_contract")',
            'manifest.get("updater_contract")',
            'manifest.get("updater_sha256")',
            "published manifest does not match this release",
            'git config user.name "hevy-otel-collector release"',
            "repos/$GITHUB_REPOSITORY/git/tags/$object_sha",
            "reusing immutable tag $TAG for this exact commit",
            "reusing existing release $TAG; published assets are verified next",
        ):
            self.assertIn(expected, release)
        self.assertLess(
            release.index("otel/opentelemetry-collector-contrib:0.156.0"),
            release.index('git tag -a "$TAG"'),
        )
        self.assertNotIn("id-token: write", release)
        self.assertNotIn("environment: otel-production", release)
        for expected in (
            "needs: release",
            "environment: otel-production",
            "permissions:\n      contents: read\n      id-token: write",
            "tailscale/github-action@306e68a486fd2350f2bfc3b19fcd143891a4a2d8",
            "tag:ci-otel-deployer",
            "ping: 100.83.92.121",
            "tailscale ssh otel-deploy@100.83.92.121",
            "needs.release.outputs.version",
            "needs.release.outputs.sha256",
        ):
            self.assertIn(expected, promotion)
        self.assertNotIn("gh release create", promotion)
        self.assertNotIn("authkey:", workflow)

    def test_promotion_preflights_gateway_tag_and_liveness(self) -> None:
        workflow = (ROOT / ".github/workflows/release.yml").read_text()
        release, promotion = workflow.split("\n  promotion:\n", maxsplit=1)
        self.assertNotIn("GATEWAY_TAG", release)
        for required in (
            "Verify the gateway has the restricted Tailscale identity",
            "GATEWAY_IP: 100.83.92.121",
            "GATEWAY_TAG: tag:otel-collector-gateway",
            '"tailscale", "status", "--json"',
            "expected exactly one Tailscale device",
            "lacks required",
            "is offline",
            "refusing promotion",
        ):
            self.assertIn(required, promotion)
        self.assertLess(
            promotion.index("Verify the gateway has the restricted Tailscale identity"),
            promotion.index("Promote the exact verified release through the gateway"),
        )

    def test_first_activation_removes_only_its_new_config_on_rollback(self) -> None:
        updater = (ROOT / "scripts/hevy-otel-collector-update").read_text()
        self.assertIn("had_previous_config=false", updater)
        self.assertIn("if [[ $had_previous_config == true ]]", updater)
        self.assertIn('rm -f -- "$CONFIG_PATH"', updater)


if __name__ == "__main__":
    unittest.main(verbosity=2)
