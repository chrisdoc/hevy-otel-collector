#!/usr/bin/env python3
"""Repository-level release checks using only Python's standard library."""
from __future__ import annotations

import hashlib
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
        result = subprocess.run(
            ["python3", "scripts/validate-config.py"], cwd=ROOT, text=True,
            capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        config = (ROOT / "config/collector.yaml").read_text()
        for required in (
            'token: "${OTEL_INGEST_BEARER_TOKEN}"',
            "file_storage/tempo:",
            "file_storage/honeycomb:",
            "authenticator: bearertokenauth",
            "syslog:",
            "otlphttp/loki:",
            "otlp/tempo:",
            "otlphttp/victoriametrics_hevy",
            "filter/hevy_metrics",
            "transform/hevy_metrics_cardinality",
            "metrics/hevy_victoriametrics:",
            "resource/router:",
            "prometheus:",
            'set(resource.attributes["service.version"]',
            'set(resource.attributes["service.name"], "hevy-worker")',
            "exporters: [otlp/tempo, otlphttp/honeycomb]",
            "exporters: [otlphttp/loki]",
            "exporters: [otlphttp/victoriametrics_hevy]",
            'context: datapoint',
            'delete_key(attributes, "mcp.tool.result.has_structured_content") where metric.name == "mcp.tool.duration_ms"',
            'delete_key(attributes, "mcp.tool.result.content_count_bucket") where metric.name == "mcp.tool.duration_ms"',
            'delete_key(attributes, "mcp.tool.result.item_count_bucket") where metric.name == "mcp.tool.duration_ms"',
            'delete_key(attributes, "mcp.tool.result.exercise_count_bucket") where metric.name == "mcp.tool.duration_ms"',
            'delete_key(attributes, "mcp.tool.result.set_count_bucket") where metric.name == "mcp.tool.duration_ms"',
            'delete_key(attributes, "error_category") where metric.name == "hevy.api.duration_ms"',
            'delete_key(attributes, "error_code") where metric.name == "hevy.api.duration_ms"',
        ):
            self.assertIn(required, config)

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
            ROOT / "scripts" / "validate-config.py",
            ROOT / ".github" / "workflows",
        )
        for source in sources:
            paths = (source,) if source.is_file() else source.rglob("*")
            for path in paths:
                if path.is_file():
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
        self.assertIn("refusing collector bundle without the required Tempo/Loki/Hevy metrics pipelines", updater)
        self.assertIn("pipeline_config=$(awk", updater)
        self.assertIn("metrics_pipeline_count", updater)
        self.assertIn(
            "processors: [memory_limiter, filter/hevy_metrics, "
            "transform/hevy_metrics_cardinality, batch]",
            updater,
        )
        self.assertIn("otlphttp/victoriametrics_hevy", updater)
        self.assertIn("OTEL_HEVY_VM_METRICS_ENDPOINT", updater)

    def test_retained_release_can_be_reactivated_only_when_unchanged(self) -> None:
        updater = (ROOT / "scripts/hevy-otel-collector-update").read_text()
        self.assertIn("re-activating retained release", updater)
        self.assertIn("existing release differs from the verified immutable release", updater)
        self.assertNotIn("refusing to overwrite existing release directory", updater)

    def test_new_release_is_assembled_then_atomically_renamed(self) -> None:
        updater = (ROOT / "scripts/hevy-otel-collector-update").read_text()
        self.assertIn('assembled_release="$stage/release"', updater)
        self.assertIn('install -m 0644 "$stage/unpacked/config/collector.yaml" "$assembled_release/config.yaml"', updater)
        self.assertIn('install -m 0644 "$stage/unpacked/manifest.json" "$assembled_release/manifest.json"', updater)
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
        sums = (output / "SHA256SUMS").read_text()
        self.assertIn(hashlib.sha256(asset.read_bytes()).hexdigest(), sums)
        with tarfile.open(asset, "r:gz") as archive:
            self.assertEqual(sorted(archive.getnames()), ["config/collector.yaml", "manifest.json"])
            for member in archive.getmembers():
                self.assertEqual(member.mode, 0o644)
            bundled = archive.extractfile("manifest.json")
            self.assertIsNotNone(bundled)
            self.assertEqual(json.load(bundled), manifest)
            config = archive.extractfile("config/collector.yaml")
            self.assertIsNotNone(config)
            self.assertNotIn("tiny" + "bird", config.read().decode().lower())
            config = archive.extractfile("config/collector.yaml")
            self.assertIsNotNone(config)
            packaged_config = config.read().decode().lower()
            self.assertNotIn("clickhouse", packaged_config)
            self.assertNotIn("tiny" + "bird", packaged_config)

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
