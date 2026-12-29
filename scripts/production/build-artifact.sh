#!/usr/bin/env bash
# Run on a disposable Linux x86_64 build checkout, not on production.
set -Eeuo pipefail
umask 022
REVISION=6f4273532db3d95f31bf118ceb42c07d83995f01
OUTPUT="${1:?Usage: build-artifact.sh OUTPUT_DIRECTORY}"
mkdir -p -- "$OUTPUT"
OUTPUT="$(cd -- "$OUTPUT" && pwd -P)"
[[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 ]]
WORK="$(mktemp -d /tmp/lhpoj-build-20270101.XXXXXXXX)"
cleanup() {
    [[ "$WORK" == /tmp/lhpoj-build-20270101.* && -d "$WORK" ]] && rm -rf -- "$WORK"
}
trap cleanup EXIT
cd -- "$WORK"
curl --fail --silent --show-error https://nodejs.org/dist/index.json -o node-index.json
VERSION="$(python3 -c 'import json; print(next(x["version"] for x in json.load(open("node-index.json")) if x["version"].startswith("v24.") and x["lts"]))')"
[[ "$VERSION" =~ ^v24\.[0-9]+\.[0-9]+$ ]]
FILE="node-$VERSION-linux-x64.tar.xz"
curl --fail --silent --show-error "https://nodejs.org/dist/$VERSION/$FILE" -o "$FILE"
curl --fail --silent --show-error "https://nodejs.org/dist/$VERSION/SHASUMS256.txt" -o SHASUMS256.txt
grep "  $FILE\$" SHASUMS256.txt | sha256sum --check -
tar -xf "$FILE"
mv "node-$VERSION-linux-x64" node
export PATH="$WORK/node/bin:$PATH"
git clone --no-checkout "${LHPOJ_SOURCE:-https://github.com/AnoTherK-ATK/LHPOJ.git}" site
git -C site checkout --detach "$REVISION"
git -C site submodule update --init --recursive
cd site
npm ci
./make_style.sh
npm --prefix frontend ci
npm --prefix frontend run build
npm --prefix frontend run test:contest
# Keep only the event server's production Node dependencies in the artifact.
npm ci --omit=dev
cd ..
python3 - "$REVISION" "$VERSION" <<'PY'
import json,sys
with open('manifest.json','w') as handle:
    json.dump({'revision':sys.argv[1],'node_version':sys.argv[2]},handle,indent=2)
PY
tar --exclude=.git --exclude=site/frontend/node_modules --exclude='site/.codex-attachments' \
    -czf "$OUTPUT/lhpoj-frontend-6f427353.tar.gz" site node manifest.json
cd -- "$OUTPUT"
sha256sum lhpoj-frontend-6f427353.tar.gz > lhpoj-frontend-6f427353.tar.gz.sha256
printf 'Artifact and checksum are ready in %s\n' "$OUTPUT"
