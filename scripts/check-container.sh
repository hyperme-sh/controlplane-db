#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
: "${QUALIFIED_DIST_DIR:?Use qualified package output}"
: "${GITHUB_SHA:?Record the qualified source revision}"
scratch=$(mktemp -d "${RUNNER_TEMP:-/tmp}/api-container.XXXXXX")
image="ghcr.io/hyperme-sh/controlplane-db/runtime:preparation-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-1}"
qualified=false
cleanup() {
  if [[ "$qualified" != true || -z "${QUALIFIED_IMAGE_OUTPUT:-}" ]]; then
    docker image rm "$image" >/dev/null 2>&1 || true
  fi
  rm -rf -- "$scratch"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
python3 scripts/prepare-runtime-context.py "$QUALIFIED_DIST_DIR" "$scratch/context"
python3 scripts/container_audit.py wheels "$scratch/context"
wheel=$(sha256sum "$scratch"/context/*.whl | cut -d ' ' -f 1)
base_image=$(awk '$1 == "FROM" { image = $2 } END { print image }' "$scratch/context/Dockerfile")
docker pull --quiet "$base_image" >/dev/null
docker image inspect "$base_image" --format '{"diff_ids":{{json .RootFS.Layers}}}' > "$scratch/selected-base.json"
docker build --build-arg "SOURCE_SHA=$GITHUB_SHA" --build-arg "WHEEL_SHA256=$wheel" --tag "$image" "$scratch/context"
docker save --output "$scratch/image.tar" "$image"
python3 scripts/assert-no-source-bundles.py "$scratch/image.tar"
python3 scripts/container_audit.py image "$scratch/image.tar" --output "$scratch/layers"
python3 scripts/verify_base.py layers "$scratch/selected-base.json" "$scratch/layers/image-config.json"
# Scan every layer, including lower-layer files hidden by a later deletion.
version=8.30.1
archive="gitleaks_${version}_linux_x64.tar.gz"
curl --disable --proto '=https' --proto-redir '=https' --retry 3 --retry-all-errors --connect-timeout 20 --max-time 120 --fail --silent --show-error --location "https://github.com/gitleaks/gitleaks/releases/download/v${version}/${archive}" -o "$scratch/$archive"
printf '%s  %s\n' 551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb "$scratch/$archive" | sha256sum --check
mkdir "$scratch/tool"
tar -xzf "$scratch/$archive" -C "$scratch/tool" gitleaks
status=0
"$scratch/tool/gitleaks" dir "$scratch/layers" --no-banner --max-archive-depth 3 --ignore-gitleaks-allow --report-format json --report-path "$scratch/findings.json" >"$scratch/scanner.log" 2>&1 || status=$?
if [[ "$status" == 1 ]]; then
  python3 scripts/classify_base_fingerprint.py "$scratch/findings.json" "$scratch/layers"
elif [[ "$status" != 0 ]]; then
  exit "$status"
fi


# Metadata and source-byte inspection only; no service or database is started.
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --mount "type=bind,src=$PWD/scripts/container_audit.py,dst=/audit.py,readonly" \
  --mount "type=bind,src=$PWD/scripts/runtime_surface.py,dst=/runtime_surface.py,readonly" \
  --mount "type=bind,src=$PWD,dst=/audit-root,readonly" \
  --entrypoint /opt/db/bin/python "$image" -I /audit.py installed /audit-root/src
# Verify the owner tools and SQL are delivered outside the installed library.
docker run --rm -i --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --mount "type=bind,src=$PWD/split-closure-schema,dst=/reviewed-split,readonly" \
  --entrypoint /opt/db/bin/python "$image" -I - <<'PYTHON'
from pathlib import Path
import subprocess
import sys

bundle = Path('/opt/controlplane-db/split-closure-schema')
names = {'001_coordinator.sql', '002_inherited_sources.sql', 'migrate.py', 'grant_owner_worker.py'}
assert {path.name for path in bundle.iterdir()} == names
for name in names:
    assert (bundle / name).read_bytes() == Path('/reviewed-split', name).read_bytes()
for name in ('migrate.py', 'grant_owner_worker.py'):
    subprocess.run([sys.executable, '-I', str(bundle / name), '--help'], check=True, stdout=subprocess.DEVNULL)
PYTHON
bash scripts/check-library-replacement.sh "$image"
printf 'Prepared image %s: %s\n' "$image" "$(docker image inspect "$image" --format '{{.Id}}')"

if [[ -n "${QUALIFIED_IMAGE_OUTPUT:-}" ]]; then
  python3 - "$image" "$GITHUB_SHA" "$QUALIFIED_IMAGE_OUTPUT" <<'PYTHON'
import json, subprocess, sys
from pathlib import Path
image, revision, output = sys.argv[1:]
image_id = subprocess.check_output(['docker', 'image', 'inspect', image, '--format', '{{.Id}}'], text=True).strip()
Path(output).write_text(json.dumps({'image': image, 'image_id': image_id, 'revision': revision}) + '\n')
PYTHON
  qualified=true
fi
