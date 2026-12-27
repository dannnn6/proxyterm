#!/usr/bin/env bash
# Read back the published release. The archive names must exactly match the locally expected set.
set -euo pipefail
cd "$(dirname "$0")/.."
tag="v$(cat VERSION)"
[[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
dir=$(mktemp -d)
trap 'rm -rf -- "$dir"' EXIT
[[ $(gh release view "$tag" --json isDraft,isPrerelease --jq '.isDraft or .isPrerelease') == false ]]
for attempt in 1 2 3; do
    if gh release download "$tag" --dir "$dir" --clobber; then break; fi
    sleep 5
done
diff <(find artifacts/ -type f -printf '%f\n' | sort) <(find "$dir" -type f -printf '%f\n' | sort)
cmp artifacts/SHA256SUMS "$dir/SHA256SUMS"
(cd "$dir" && sha256sum --check SHA256SUMS)
gh release view "$tag" --json url,assets --jq '.url, (.assets[] | [.name, .size] | @tsv)'
