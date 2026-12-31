#!/usr/bin/env bash
#
# lib/rsync-fallback/rsync 的自测：同一份源目录分别用真正的 rsync 和替代脚本拷贝，逐项比较
# 结果（类型、权限、属主、大小、链接目标、硬链接数、普通文件的修改时间）和退出状态。
# 需要能正常做本地拷贝的 rsync，所以在普通主机或板子上运行，不要在 SpacemiT Studio 实例里运行。
#
#   packaging/tests/run-rsync-fallback-test.sh

set -uo pipefail

here=$(cd -- "$(dirname -- "$0")" && pwd)
wrapper="$here/../lib/rsync-fallback/rsync"
real=$(command -v rsync) || { echo "需要安装 rsync 作为对照。" >&2; exit 2; }
tmp=$(mktemp -d)
cleanup() { chmod -R u+w -- "$tmp" 2>/dev/null; rm -rf -- "$tmp"; }
trap cleanup EXIT
cd -- "$tmp" || exit 2

pass=0
fail=0
ok() { pass=$((pass + 1)); echo "通过: $*"; }
bad() { fail=$((fail + 1)); echo "失败: $*"; }

# 源目录：嵌套目录、只含非 .h 文件的目录、空目录、带空格的名字、符号链接（含悬空）、
# 硬链接、FIFO、非默认权限和 setgid 目录、秒以下的修改时间。
mkdir -p src/a/b src/a-b src/empty src/onlytxt "src/sp ace"
echo h > src/a/b/x.h
echo t > src/a/b/x.txt
echo ab > src/a-b/y.h
echo r > src/top.h
ln -s top.h src/link.h
ln -s missing src/a/dang.h
echo s > "src/sp ace/s.h"
echo o > src/onlytxt/o.txt
echo hl > src/a/h1.h
ln src/a/h1.h src/a/h2.h
mkfifo src/fifo
chmod 0750 src/a
chmod 0700 src/a/b
chmod 0600 src/top.h
chmod 2755 src/empty
touch -d '2020-01-02 03:04:05.987654321' src/top.h src/a/b/x.txt

# 第二个参数为 times 时还比较普通文件的修改时间（rsync -a 保留，头文件筛选不保留）。
listing() {
    (cd -- "$1" && find . -printf '%P|%y|%m|%u|%g|%l|%s|%n\n' | sort
     if [ "${2:-}" = times ]; then find . -type f -printf '%P|%T@\n' | sort; fi)
}

# 用例名 rsync 参数...（目标写成相对路径，在 real/ 和 wrap/ 两个目录里分别执行）
compare() {
    local name=$1 rr rw times=""
    shift
    [ "$1" != -a ] || times="times"
    chmod -R u+w real wrap 2>/dev/null
    rm -rf real wrap
    mkdir -p real/pre wrap/pre
    echo keep > real/pre/k
    # 归档用例也会核对保留文件的时间。分两次写入可能恰好跨过时钟刻度。
    cp -p -- real/pre/k wrap/pre/k || exit 2
    (cd real && "$real" "$@") > /dev/null 2>&1
    rr=$?
    # REAL_RSYNC 指向 false：替代脚本若把这条交给真正的 rsync，结果就会不同。
    (cd wrap && REAL_RSYNC=/bin/false bash "$wrapper" "$@") > /dev/null 2>&1
    rw=$?
    if { [ "$rr" -eq 0 ] && [ "$rw" -eq 0 ]; } || { [ "$rr" -ne 0 ] && [ "$rw" -ne 0 ]; }; then
        if diff <(listing real "$times") <(listing wrap "$times") > "$tmp/diff.txt"; then
            ok "$name"
            return
        fi
        head -n 10 "$tmp/diff.txt"
    fi
    bad "$name（退出状态 rsync $rr，替代脚本 $rw）"
}

H=(-mrl '--include=*/' '--include=*\.h' '--exclude=*')
for mask in 022 077; do
    umask "$mask"
    compare "umask $mask 归档：源/ 拷到当前目录" -a "$tmp/src/" .
    compare "umask $mask 归档：目标目录不存在" -a "$tmp/src/" new
    compare "umask $mask 归档：目标上级目录不存在时失败" -a "$tmp/src/" no/such
    compare "umask $mask 头文件：源不带 /" "${H[@]}" "$tmp/src" .
    compare "umask $mask 头文件：源带 /" "${H[@]}" "$tmp/src/" .
    compare "umask $mask 头文件：目标目录不存在" "${H[@]}" "$tmp/src/" out
    compare "umask $mask 头文件：没有 .h、源不带 /" "${H[@]}" "$tmp/src/onlytxt" out
    compare "umask $mask 头文件：没有 .h、源带 /" "${H[@]}" "$tmp/src/onlytxt/" out
    chmod 0555 src/a src/a/b
    compare "umask $mask 头文件：源目录只读" "${H[@]}" "$tmp/src" out
    compare "umask $mask 归档：源目录只读" -a "$tmp/src/" out
    chmod 0750 src/a
    chmod 0700 src/a/b
done
umask 022

# 目标里已有指向别处的符号链接：要被替换，不能写到链接指向的文件里。
for form in 头文件 归档; do
    chmod -R u+w real wrap 2>/dev/null
    rm -rf real wrap outside-real outside-wrap
    mkdir -p real/inc wrap/inc
    echo outside > outside-real
    echo outside > outside-wrap
    ln -s ../../outside-real real/inc/top.h
    ln -s ../../outside-wrap wrap/inc/top.h
    if [ "$form" = 头文件 ]; then args=("${H[@]}"); else args=(-a); fi
    (cd real && "$real" "${args[@]}" "$tmp/src/" inc) > /dev/null 2>&1
    (cd wrap && REAL_RSYNC=/bin/false bash "$wrapper" "${args[@]}" "$tmp/src/" inc) > /dev/null 2>&1
    if diff <(listing real) <(listing wrap) > /dev/null && [ "$(cat outside-wrap)" = outside ]; then
        ok "$form：替换目标里已有的符号链接"
    else
        bad "$form：替换目标里已有的符号链接"
    fi
done

# 不认识的写法原样交给真正的 rsync，前面加 --no-inc-recursive。
passthrough() {  # 用例名 期望输出 参数...
    local name=$1 expect=$2 got
    shift 2
    got=$(REAL_RSYNC=/bin/echo bash "$wrapper" "$@")
    if [ "$got" = "$expect" ]; then ok "转交：$name"; else bad "转交：$name，得到 [$got]"; fi
}
passthrough "规则顺序不同" "--no-inc-recursive -mrl --exclude=* --include=*/ --include=*\\.h src dst" \
    -mrl '--exclude=*' '--include=*/' '--include=*\.h' src dst
passthrough "源不带 /" "--no-inc-recursive -a src dst" -a src dst
passthrough "--delete 和 --link-dest" "--no-inc-recursive --delete --link-dest=x/ -a src/ ." \
    --delete --link-dest=x/ -a src/ .
passthrough "多个源" "--no-inc-recursive -a src/ src/a/ dst" -a src/ src/a/ dst
passthrough "远程路径" "--no-inc-recursive -a host:src/ dst" -a host:src/ dst
passthrough "目标在源里面" "--no-inc-recursive -a src/ src/nested" -a src/ src/nested

# REAL_RSYNC 写错时不能无限循环（真正的 rsync 卡住正是这个脚本要避免的）。
mkdir bin
cp -- "$wrapper" bin/rsync
for value in rsync "$tmp/bin/rsync" /no/such/rsync; do
    if out=$(REAL_RSYNC=$value PATH="$tmp/bin:$PATH" timeout 10 rsync --version 2>&1) \
        && [[ $out == *"rsync"*"version"* ]]; then
        ok "REAL_RSYNC=$value 时找到真正的 rsync"
    else
        bad "REAL_RSYNC=$value 时没有找到真正的 rsync"
    fi
done

echo
echo "通过 $pass 项，失败 $fail 项"
[ "$fail" -eq 0 ]
