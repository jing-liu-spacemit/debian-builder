#!/bin/bash
# 镜像 SpacemiT 适配源，加入自己的包并签名发布。
# 设备从自建站点取适配包和应用，保留 Debian 官方源和安全更新。
# 本文件位于本仓库 customer-archive/ 目录，使用说明见同目录 README.md。
set -euo pipefail

# Acme 是虚构的示例厂商。请按自己的环境修改默认值。
uri=${CUSTOMER_UPSTREAM_URI:-https://archive.spacemit.com/debian}
suite=${CUSTOMER_UPSTREAM_SUITE:-trixie-rva22-stable}
distribution=${CUSTOMER_DISTRIBUTION:-acme-trixie}
components=${CUSTOMER_COMPONENTS:-main non-free-firmware}
origin=${CUSTOMER_ORIGIN:-ACME}
label=${CUSTOMER_LABEL:-ACME}
mirror_name=${CUSTOMER_MIRROR:-upstream}
repo_name=${CUSTOMER_OWN_REPO:-own}
# 发布名同时是客户端 URL 的最后一段，例如发布名 debian 对应 .../debian。
publish_name=${CUSTOMER_PUBLISH_NAME:-debian}
gpg_key=${CUSTOMER_GPG_KEY:-}
# 只镜像自己用到的包时填过滤表达式，例如 'Name (% linux-image-k3-uefi) | linux-base'。
filter=${CUSTOMER_FILTER:-}
# 日期标识上游快照。当天只需更新自有包时，可以沿用同一轮上游。
date=${CUSTOMER_DATE:-$(date +%Y%m%d)}

usage() {
    cat <<'USAGE'
Acme 是虚构的示例厂商。建源前把 CUSTOMER_DISTRIBUTION、CUSTOMER_ORIGIN 和 CUSTOMER_LABEL 换成自己的值。
先按需导入上游密钥：gpg --no-default-keyring --keyring trustedkeys.gpg --import <公钥>

  customer-archive.sh mirror          同步上游套件，按 CUSTOMER_DATE 给每个组件建一份本轮快照
  customer-archive.sh add <deb>...    把自有包加进自有仓库，等待下次 publish
  customer-archive.sh publish         为自有仓库建快照，与本轮上游快照合并后签名发布
  customer-archive.sh rollback <日期> 切回指定日期的上游快照，保留已发布的自有包

环境变量：CUSTOMER_UPSTREAM_URI、CUSTOMER_UPSTREAM_SUITE、CUSTOMER_DISTRIBUTION、
CUSTOMER_COMPONENTS（必须含 main）、CUSTOMER_ORIGIN、CUSTOMER_LABEL、CUSTOMER_MIRROR、
CUSTOMER_OWN_REPO、CUSTOMER_PUBLISH_NAME、CUSTOMER_GPG_KEY、CUSTOMER_DATE、CUSTOMER_FILTER。
日期为八位数字，默认取今天。仅更新自有包时，沿用已镜像的日期，执行 add 和 publish 即可。
同一日期只镜像一次。旧快照保留以备回退。回退后请将 CUSTOMER_DATE 也改为上游快照日期。

Acme is a fictional vendor. See README_EN.md for the command reference and links to the setup guide.

  customer-archive.sh mirror          Save one upstream snapshot per component
  customer-archive.sh add FILE.deb... Stage packages for the next publication
  customer-archive.sh publish         Sign and publish the selected release
  customer-archive.sh rollback DATE   Restore upstream while keeping your published packages

Use an eight-digit CUSTOMER_DATE (YYYYMMDD). Mirror once per date.
For app updates, keep the upstream date and run add, then publish.
After rollback, set CUSTOMER_DATE to the restored date before publishing again.
Use CUSTOMER_GPG_KEY for the signing key fingerprint. Test on a separate site.
USAGE
}

die() { echo "$*" >&2; exit 1; }
need() { command -v "$1" >/dev/null || die "缺少 $1。Missing $1. On Debian 13, run apt-get install aptly gnupg python3."; }

read -ra component_list <<<"$components"
validate_round() {
    [[ $1 =~ ^[0-9]{8}$ ]] || die '日期须为 8 位数字。Use YYYYMMDD, for example 20261201.'
    local component seen=" "
    for component in "${component_list[@]}"; do
        [[ $component =~ ^[[:alnum:]][[:alnum:]_.+-]*$ ]] || die "组件名无效 / Invalid component $component"
        [[ $seen != *" $component "* ]] || die "组件名重复 / Duplicate component $component"
        seen+="$component "
    done
    [[ $seen = *" main "* ]] || die '组件列表须含 main。Include main in CUSTOMER_COMPONENTS.'
}

cmd_mirror() {
    need aptly
    validate_round "$date"
    local component
    for component in "${component_list[@]}"; do
        local name=$mirror_name-$component
        if ! aptly mirror show "$name" >/dev/null 2>&1; then
            local options=(-architectures=riscv64 -with-sources -keyring=trustedkeys.gpg) # 无过滤时镜像整个组件
            if [[ -n $filter ]]; then options+=(-filter="$filter" -filter-with-deps); fi
            aptly mirror create "${options[@]}" "$name" "$uri" "$suite" "$component"
        fi
        aptly mirror update "$name"
    done
    for component in "${component_list[@]}"; do
        aptly snapshot create "$mirror_name-$component-$date" from mirror "$mirror_name-$component" >/dev/null
        printf '已建上游快照 / Snapshot %s, 包数 / packages %s\n' "$mirror_name-$component-$date" \
            "$(aptly snapshot show -with-packages "$mirror_name-$component-$date" | sed -n 's/^Number of packages: //p')"
    done
    echo "下一步 / Next: customer-archive.sh add FILE.deb..."
}

cmd_add() {
    (( $# )) || die '请提供软件包。Specify at least one .deb file.'
    need aptly
    local deb
    for deb in "$@"; do
        [[ -f $deb && ${deb##*/} =~ \.deb$ ]] || die "请检查软件包路径 / Expected a .deb file at $deb"
    done
    aptly repo show "$repo_name" >/dev/null 2>&1 ||
        aptly repo create -distribution="$distribution" -component=main "$repo_name" >/dev/null
    aptly repo add "$repo_name" "$@"
    echo "请核对待发布的软件包。Review the staged packages in $repo_name before publishing."
    aptly repo show -with-packages "$repo_name" | sed -n '/^Packages:/,$p'
}

# 回退只替换上游。即便执行过 add，也只取当前发布所引用的自有快照。
published_own() {
    python3 - "$distribution" "$publish_name" "$mirror_name" "$repo_name" <<'PY'
import json
import re
import subprocess
import sys

distribution, prefix, mirror, repo = sys.argv[1:]


def show(kind, *args):
    return json.loads(subprocess.check_output(["aptly", kind, "show", "-json", *args]))


published = show("publish", distribution, prefix)
mains = [s["Name"] for s in published["Sources"] if s["Component"] == "main"]
if published["SourceKind"] != "snapshot" or len(mains) != 1 or not re.fullmatch(r"merged-\d{8}(-\d+)?", mains[0]):
    sys.exit("当前 main 快照来自其他流程。This tool did not create the published main snapshot.")
sources = show("snapshot", mains[0]).get("Snapshots", [])
if len(sources) != 2 or not re.fullmatch(re.escape(mirror) + r"-main-\d{8}", sources[0]["Name"]):
    sys.exit("无法确认上游快照。Cannot identify the published upstream snapshot.")
own = sources[1]["Name"]
# 旧版只创建名为 own 的自有快照。保留旧发布的回退路径。
if sources[1]["SourceKind"] != "local" or not (own == "own" or re.fullmatch(re.escape(repo) + r"-\d{8}(-\d+)?", own)):
    sys.exit("无法确认自有快照。Cannot identify the published customer snapshot.")
print(own)
PY
}

publish_round() {
    local action=$1 day=$2 component name suffix="$2" n=1 own_snapshot
    local -a snapshots=()
    need aptly
    validate_round "$day"
    [[ -n $gpg_key ]] || die '请指定签名密钥指纹。Set CUSTOMER_GPG_KEY to your signing key fingerprint.'
    for component in "${component_list[@]}"; do
        name=$mirror_name-$component-$day
        aptly snapshot show "$name" >/dev/null 2>&1 || die "缺少上游快照 $name。Check the upstream date or run mirror for a new date."
    done

    # 合并快照仍引用已发布的自有快照。每次保留旧快照，允许同日再次发布。
    while aptly snapshot show "merged-$suffix" >/dev/null 2>&1 ||
          aptly snapshot show "$repo_name-$suffix" >/dev/null 2>&1; do
        n=$((n + 1))
        suffix="$day-$n"
    done
    if [[ $action = rollback ]]; then
        need python3
        own_snapshot=$(published_own) || die '未找到已发布的自有包，未切换软件源。No published customer packages found. Repository unchanged.'
    else
        aptly repo show "$repo_name" >/dev/null 2>&1 || die "还没有自有仓库 $repo_name。Run add before publishing."
        own_snapshot="$repo_name-$suffix"
        aptly snapshot create "$own_snapshot" from repo "$repo_name" >/dev/null
    fi
    aptly snapshot merge -no-remove "merged-$suffix" "$mirror_name-main-$day" "$own_snapshot" >/dev/null
    for component in "${component_list[@]}"; do
        if [[ $component = main ]]; then
            snapshots+=("merged-$suffix")
        else
            snapshots+=("$mirror_name-$component-$day")
        fi
    done
    local component_arg
    component_arg=$(IFS=,; echo "${component_list[*]}")
    if [[ $action = rollback ]] || aptly publish show "$distribution" "$publish_name" >/dev/null 2>&1; then
        aptly publish switch -gpg-key="$gpg_key" -component="$component_arg" \
            "$distribution" "$publish_name" "${snapshots[@]}"
    else
        aptly publish snapshot -gpg-key="$gpg_key" -distribution="$distribution" \
            -origin="$origin" -label="$label" -architectures=riscv64,source \
            -component="$component_arg" "${snapshots[@]}" "$publish_name"
    fi
    aptly publish list
    echo "上游日期 / Upstream $day, 自有快照 / customer $own_snapshot, main merged-$suffix"
    if [[ $action = rollback ]]; then
        echo "继续更新自有包前先设置上游日期。Before the next publication run export CUSTOMER_DATE=$day"
    fi
    echo "发布目录 / Serve ~/.aptly/public/$publish_name"
    echo "客户端地址 / Client URL https://<your-site>/$publish_name, 套件 / suite $distribution"
}

# Never let an extra flag such as "publish --dry-run" reach a real publication.
if (( $# == 2 )) && [[ $2 == -h || $2 == --help ]]; then
    case $1 in mirror|add|publish|rollback) usage; exit 0 ;; esac
fi
case ${1:-} in
    mirror|publish)
        (( $# == 1 )) || die "$1 不接受额外参数。$1 takes no arguments. See --help."
        if [[ $1 == mirror ]]; then cmd_mirror; else publish_round publish "$date"; fi
        ;;
    add) shift; cmd_add "$@" ;;
    rollback)
        (( $# == 2 )) || die '请指定一个上游日期。Use rollback YYYYMMDD.'
        publish_round rollback "$2"
        ;;
    -h|--help|'') usage ;;
    *) usage >&2; exit 2 ;;
esac
