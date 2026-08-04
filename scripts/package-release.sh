#!/usr/bin/env bash
# Build the immutable, secret-free release assets. It never contacts GitHub.
set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
version=$(tr -d '\r\n' < "$repo_root/VERSION")
output_dir="$repo_root/dist"

if [[ ${1:-} == "--output" && $# == 2 ]]; then
	output_dir=$2
elif [[ $# != 0 ]]; then
	echo "usage: $0 [--output DIRECTORY]" >&2
	exit 64
fi

if [[ ! $version =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$ ]]; then
	echo "VERSION is not a valid semver: $version" >&2
	exit 65
fi

mkdir -p -- "$output_dir"
output_dir=$(cd "$output_dir" && pwd)
asset="hevy-otel-collector-$version.tar.gz"
config="$repo_root/config/collector.yaml"
updater="$repo_root/scripts/hevy-otel-collector-update"
source_commit=$(git -C "$repo_root" rev-parse HEAD 2>/dev/null || printf 'uncommitted')
[[ -r $config ]] || { echo "missing collector config: $config" >&2; exit 66; }
[[ -x $updater ]] || { echo "bundled updater must be executable: $updater" >&2; exit 66; }

python3 - "$config" "$updater" "$output_dir/manifest.json" "$version" "$source_commit" "$asset" <<'PY'
import hashlib
import json
import pathlib
import sys

config, updater, manifest = map(pathlib.Path, sys.argv[1:4])
version, commit, asset = sys.argv[4:]
config_data = config.read_bytes()
updater_data = updater.read_bytes()
payload = {
    "bundle_version": version,
    "config_sha256": hashlib.sha256(config_data).hexdigest(),
    "collector_release_contract": "hevy-observability-v1",
    "collector_release_contract_version": 1,
    "otelcol_contrib_version": "0.156.0",
    "release_asset": asset,
    "schema_version": 1,
    "source_commit": commit,
    "updater_contract": "hevy-otel-collector-updater-v1",
    "updater_contract_version": 1,
    "updater_path": "scripts/hevy-otel-collector-update",
    "updater_sha256": hashlib.sha256(updater_data).hexdigest(),
}
pathlib.Path(manifest).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
PY

python3 - "$config" "$updater" "$output_dir/manifest.json" "$output_dir/$asset" <<'PY'
import gzip
import pathlib
import tarfile
import sys

config, updater, manifest, archive = map(pathlib.Path, sys.argv[1:])
with archive.open("wb") as raw:
    with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tar:
            for source, name in (
                (config, "config/collector.yaml"),
                (manifest, "manifest.json"),
                (updater, "scripts/hevy-otel-collector-update"),
            ):
                info = tar.gettarinfo(str(source), arcname=name)
                info.mtime = 0
                info.uid = info.gid = 0
                info.uname = info.gname = "root"
                info.mode = 0o755 if source == updater else 0o644
                with source.open("rb") as handle:
                    tar.addfile(info, handle)
PY

(cd "$output_dir" && sha256sum "$asset" manifest.json > SHA256SUMS)
printf 'release asset: %s\nmanifest: %s\nchecksums: %s\n' \
	"$output_dir/$asset" "$output_dir/manifest.json" "$output_dir/SHA256SUMS"
