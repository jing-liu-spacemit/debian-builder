#!/bin/bash
# Run this file from debian-builder after ./builder setup image.
# Acme is the fictional manufacturer in the example. Keep your changes in a copy.
set -eu
board=k3
release=v1.0.1
version=1.1

if [[ ! -x ./builder ]]; then
    echo "Run this script from the debian-builder directory." >&2
    exit 1
fi

app=$(cd -- "$(dirname -- "$0")" && pwd)
out="out/$board"
name="my-box-$board-$release-$version"
packages="$out/packages-$version"

# Keep optional shared and board-specific lists next to this script.
extra=()
for list in "$app/package-lists/common.list" "$app/package-lists/$board.list"; do
    if [[ -e "$list" || -L "$list" ]]; then extra+=(--package-list "$list"); fi
done
preview=0
for option in "$@"; do
    case "$option" in
        --dry-run) preview=1 ;;
        --use-apt|--offline) extra+=("$option") ;;
        *) echo "Usage: $0 [--dry-run] [--use-apt | --offline]" >&2; exit 2 ;;
    esac
done

# Preview the actual package metadata even when the product has never been built.
if ((preview)); then
    packages=$(mktemp -d)
    trap 'rm -rf -- "$packages"' EXIT
    extra+=(--dry-run)
fi

"$app/build.sh" "$packages"
./builder image "$board" --release "$release" \
    --deb "$packages/acme-release_${version}_all.deb" \
    "${extra[@]}" \
    --output "$out/$name.tar.gz"

if ((!preview)); then
    (cd "$out" && sha256sum -c "$name.tar.gz.sha256")
fi
