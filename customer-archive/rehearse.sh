#!/bin/bash
# 在干净的 Debian 13 容器里演练 customer-archive.sh 全流程：
# 镜像上游（只取 K3 内核相关包以省流量）→ 加自有包 → 签名发布 → 客户端只配自建源 → 切换与回退。
#
# 运行方式：从本仓库根目录执行，把本目录挂到 /s；/in 放上游公钥 spacemit-rva22.gpg（先核对摘要）。
# 如果上游站点使用私有证书，把根证书 .crt 文件也放进 /in；不放就跳过，不会报错。
#   docker run --rm -v "$PWD/customer-archive:/s:ro" -v "<公钥目录>:/in:ro" \
#     debian:13 bash /s/rehearse.sh --mirror https://archive2.spacemit.com/debian
# 最后一行打印 REHEARSAL_OK 才算通过。
set -euo pipefail
export LC_ALL=C
export DEBIAN_FRONTEND=noninteractive
mirror=https://archive.spacemit.com/debian
if (( $# )); then
    if [[ $# != 2 || $1 != --mirror || ! ${2:-} =~ ^https://[[:alnum:]][[:alnum:].:-]*(/[[:alnum:]_~./-]*)?$ ]]; then
        echo 'Usage: bash /s/rehearse.sh [--mirror https://HOST/PATH]' >&2
        exit 2
    fi
    mirror=${2%/}
fi
export CUSTOMER_UPSTREAM_URI="$mirror"
printf 'Rehearsal source: %s\n' "$CUSTOMER_UPSTREAM_URI"
export CUSTOMER_UPSTREAM_SUITE=trixie-rva22-stable
export CUSTOMER_DISTRIBUTION=acme-trixie
export CUSTOMER_ORIGIN=ACME
export CUSTOMER_LABEL=ACME
export CUSTOMER_MIRROR=upstream
export CUSTOMER_OWN_REPO=own
export CUSTOMER_PUBLISH_NAME=debian
export CUSTOMER_DATE=20261210
export CUSTOMER_FILTER='linux-image-k3-uefi'

# 私有根证书可选：/in 里有 .crt 才安装，没有这一环节就跳过。
extra_ca=0
if [ -d /in ]; then
    for cert in /in/*.crt; do
        [ -e "$cert" ] || continue
        install -D -m 0644 "$cert" "/usr/local/share/ca-certificates/$(basename "$cert")"
        extra_ca=1
    done
fi
apt-get --error-on=any update -qq >/dev/null
apt-get install -y -qq aptly gnupg ca-certificates python3 >/dev/null
if [ "$extra_ca" = 1 ]; then
    update-ca-certificates >/dev/null
fi

[ -f /in/spacemit-rva22.gpg ] || {
    echo '缺少 /in/spacemit-rva22.gpg：把上游公钥放进 /in 再运行。' >&2
    exit 1
}
echo '2dc5158e12da241b8ce387ef410cbda3cc577149b3d114d4b3234952840e3543  /in/spacemit-rva22.gpg' | sha256sum -c -
gpg --no-default-keyring --keyring trustedkeys.gpg --import /in/spacemit-rva22.gpg 2>/dev/null

step() { printf '\n===== %s\n' "$1"; }

step '生成演练用的临时签名密钥 / Create a temporary rehearsal key'
cat > /tmp/keyparams <<'EOF'
%no-protection
Key-Type: eddsa
Key-Curve: ed25519
Name-Real: ACME Archive
Name-Email: archive@example.com
Expire-Date: 0
%commit
EOF
gpg --batch --gen-key /tmp/keyparams 2>/dev/null
CUSTOMER_GPG_KEY=$(gpg --list-secret-keys --with-colons | awk -F: '/^fpr/{print $10; exit}')
export CUSTOMER_GPG_KEY
gpg --export "$CUSTOMER_GPG_KEY" > /tmp/acme-archive.gpg
echo "fingerprint=$CUSTOMER_GPG_KEY"

step 'mirror'
# Only the K3 metapackage from the verified index is needed for this drill.
# Pre-create these two throwaway mirrors so the production command can reuse
# them without changing its normal source and dependency selection.
for component in main non-free-firmware; do
    aptly mirror create -architectures=riscv64 -keyring=trustedkeys.gpg \
        -filter="$CUSTOMER_FILTER" -with-sources=false -filter-with-deps=false \
        "$CUSTOMER_MIRROR-$component" "$CUSTOMER_UPSTREAM_URI" "$CUSTOMER_UPSTREAM_SUITE" "$component"
done
/s/customer-archive.sh mirror || exit 1

step 'add：自有配置包 + 覆盖上游内核元包版本'
mkdir -p /tmp/pkg/acme-config/DEBIAN /tmp/pkg/acme-config/etc
printf 'acme\n' > /tmp/pkg/acme-config/etc/acme-release
cat > /tmp/pkg/acme-config/DEBIAN/control <<'EOF'
Package: acme-config
Version: 1.0.0
Architecture: all
Maintainer: ACME <ops@example.com>
Description: ACME product configuration
EOF
meta=$(aptly snapshot show -with-packages upstream-main-$CUSTOMER_DATE |
    sed -n 's/^ *linux-image-k3-uefi_\(.*\)_riscv64$/\1/p' | sort -V | tail -1)
test -n "$meta" || { echo "上游快照中没有 K3 内核元包。" >&2; exit 1; }
echo "上游最新内核元包：$meta"
mkdir -p /tmp/pkg/meta/DEBIAN
cat > /tmp/pkg/meta/DEBIAN/control <<EOF
Package: linux-image-k3-uefi
Version: ${meta}+acme1
Architecture: riscv64
Maintainer: ACME <ops@example.com>
Description: ACME kernel metapackage
EOF
mkdir -p /tmp/debs
dpkg-deb --build /tmp/pkg/acme-config /tmp/debs/ >/dev/null
dpkg-deb --build /tmp/pkg/meta /tmp/debs/ >/dev/null
/s/customer-archive.sh add /tmp/debs/*.deb || exit 1

step 'publish'
/s/customer-archive.sh publish || exit 1
aptly snapshot show -with-packages merged-$CUSTOMER_DATE | sed -n '/^Packages:/,$p' | grep -E 'acme-config|linux-image-k3-uefi_' || exit 1

step '客户端只配自建源'
cd ~/.aptly/public
python3 -m http.server 8080 --bind 127.0.0.1 >/tmp/http.log 2>&1 &
server=$!
trap 'kill "$server" 2>/dev/null || true' EXIT
sleep 1
mkdir -p /tmp/client/etc/apt/sources.list.d /tmp/client/etc/apt/preferences.d \
    /tmp/client/state/lists/partial /tmp/client/cache/archives/partial
cp /tmp/acme-archive.gpg /tmp/client/acme-archive.gpg
cat > /tmp/client/etc/apt/sources.list.d/acme.sources <<'EOF'
Types: deb
URIs: http://127.0.0.1:8080/debian
Suites: acme-trixie
Components: main non-free-firmware
Architectures: riscv64
Signed-By: /tmp/client/acme-archive.gpg
EOF
: > /tmp/client/etc/apt/sources.list
APTOPT=(-o Dir::Etc=/tmp/client/etc/apt -o Dir::State=/tmp/client/state
        -o Dir::Cache=/tmp/client/cache -o APT::Architectures::=riscv64)
check_candidate() {
    local candidate
    apt-get "${APTOPT[@]}" --error-on=any update
    candidate=$(apt-cache "${APTOPT[@]}" policy acme-config | awk '/Candidate:/ {print $2}')
    [[ $candidate = "$1" ]] || { echo "acme-config 候选版本为 $candidate，预期 $1。" >&2; exit 1; }
    echo "acme-config candidate $candidate"
}
check_candidate 1.0.0
apt-cache "${APTOPT[@]}" policy linux-image-k3-uefi acme-config
install -d -o _apt -m 0755 /tmp/client/downloads
(
    cd /tmp/client/downloads
    apt-get "${APTOPT[@]}" download linux-image-k3-uefi >/dev/null
    package="linux-image-k3-uefi_${meta}+acme1_riscv64.deb"
    cmp "/tmp/debs/$package" "$package"
    echo "Verified customer package: $package"
)
grep -rFn "$CUSTOMER_UPSTREAM_URI" /tmp/client/etc/apt/sources.list.d/ && { echo '客户端仍配置了上游地址'; exit 1; }

add_config() {
    sed -i "s/^Version:.*/Version: $1/" /tmp/pkg/acme-config/DEBIAN/control
    dpkg-deb --build /tmp/pkg/acme-config /tmp/debs/ >/dev/null
    /s/customer-archive.sh add "/tmp/debs/acme-config_${1}_all.deb"
}

# 两轮上游的文件可能完全相同。直接核对当前发布所引用的各组件和来源快照。
check_publication() {
    python3 - "$1" "$2" <<'PY'
import json
import subprocess
import sys


def show(kind, *args):
    return json.loads(subprocess.check_output(["aptly", kind, "show", "-json", *args]))


day, own = sys.argv[1:]
published = show("publish", "acme-trixie", "debian")
parts = {s["Component"]: s["Name"] for s in published["Sources"]}
if parts.get("non-free-firmware") != f"upstream-non-free-firmware-{day}":
    sys.exit(f"Unexpected published components: {parts}")
sources = [s["Name"] for s in show("snapshot", parts["main"])["Snapshots"]]
if sources != [f"upstream-main-{day}", own]:
    sys.exit(f"Unexpected published main sources: {sources}")
print(f"Checked upstream {day} and application snapshot {own}")
PY
}

check_publication 20261210 own-20261210
# 演练服务器按秒判断文件修改时间。同秒切换会返回 304，让客户端误用旧索引。
step '添加第二个版本，切换上游快照 / Add a second version and switch the upstream snapshot'
export CUSTOMER_DATE=20261211
/s/customer-archive.sh mirror >/dev/null
add_config 1.1.0
sleep 1
/s/customer-archive.sh publish | tail -5
check_publication 20261211 own-20261211
check_candidate 1.1.0

step 'rollback：保留已发布的第二版，第三版还在等待发布'
add_config 1.2.0
previous=20261210
sleep 1
/s/customer-archive.sh rollback "$previous" | tail -4
export CUSTOMER_DATE="$previous"
check_publication 20261210 own-20261211
check_candidate 1.1.0
aptly snapshot show -with-packages merged-20261210 | grep 'acme-config_1.0.0_all'

step '只发应用：继续沿用退回的上游快照'
sleep 1
/s/customer-archive.sh publish | tail -4
check_publication 20261210 own-20261210-3
check_candidate 1.2.0
echo REHEARSAL_OK
