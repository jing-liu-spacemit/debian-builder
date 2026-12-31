#!/bin/bash
# Build the factory package and a second version for an upgrade/rollback exercise.
set -euo pipefail
umask 022
here=$(cd -- "$(dirname -- "$0")" && pwd)
out=${1:-out/acme-packages}
mkdir -p -- "$out"
out=$(realpath -- "$out")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
export SOURCE_DATE_EPOCH=1704067200
install -Dm755 "$here/acme-info" pkg/usr/bin/acme-info
mkdir -p pkg/DEBIAN pkg/usr/share/acme-release
for version in 1.1 1.2; do
    cat >pkg/DEBIAN/control <<EOF
Package: acme-release
Version: $version
Architecture: all
Maintainer: Acme <dev@example.invalid>
Description: Print the product name and software version
EOF
    printf '%s\n' "$version" >pkg/usr/share/acme-release/version
    dpkg-deb --root-owner-group --build pkg "acme-release_${version}_all.deb"
done
sha256sum -- *.deb >SHA256SUMS

# Reuse identical builds, but never overwrite someone's modified packages.
for file in *.deb SHA256SUMS; do
    if [ -L "$out/$file" ] || { [ -e "$out/$file" ] && ! cmp -s -- "$file" "$out/$file"; }; then
        echo "Keep $out/$file. Choose another output directory." >&2
        exit 1
    fi
done
for file in *.deb SHA256SUMS; do
    if [ ! -e "$out/$file" ]; then cp -- "$file" "$out/"; fi
done
(cd "$out" && sha256sum -c SHA256SUMS)
echo "$out"
