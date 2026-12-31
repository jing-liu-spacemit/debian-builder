#!/bin/bash
# Prepare APT_CONFIG for the one apt-get update inside an image build.
# Debian's 50appstream also unpacks a desktop catalog and thousands of icons
# into /var/lib/swcatalog. They are cache data, and some icon names cannot be
# represented by debugfs. Leave the real configuration and package hooks intact.
set -eu
cd -- "${1:?image root required}"
parts=tmp/integrate-debs/apt.conf.d
mkdir -- "$parts"
for fragment in etc/apt/apt.conf.d/*; do
    [ -f "$fragment" ] || continue
    [ "${fragment##*/}" != 50appstream ] || continue
    ln -s -- "../../../$fragment" "$parts/"
done
printf 'Dir::Etc::Parts "/%s";\n' "$parts" > tmp/integrate-debs/indexes.conf
