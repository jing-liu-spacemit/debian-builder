#!/usr/bin/env bash
#
# rootfs_delta.py 的自测：造一个小 ext4 镜像，导出、改动、写回，再重新导出与预期比较。
# 需要 root（导出时恢复属主、创建设备文件）和 e2fsprogs 1.47 或更新版本。
#
#   sudo packaging/tests/run-rootfs-delta-test.sh

set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "需要 root，请用 sudo 运行。" >&2; exit 2; }
here=$(cd -- "$(dirname -- "$0")" && pwd)
delta="$here/../lib/rootfs_delta.py"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT

fail() { echo "失败: $*" >&2; exit 1; }

# 目录树的元数据清单：类型、权限（含 setuid/setgid/粘滞位）、属主、大小、链接目标、设备号，
# 以及硬链接分组。/tmp、/dev 的内容和 lost+found 不写回，不列入。
listing() {
    python3 - "$1" <<'PY'
import os, stat, sys
root = sys.argv[1]
rows, groups = [], {}
for dirpath, dirnames, filenames in os.walk(root):
    rel_dir = os.path.relpath(dirpath, root)
    rel_dir = '' if rel_dir == '.' else rel_dir
    if rel_dir.split('/')[0] in ('tmp', 'dev', 'lost+found'):
        dirnames[:] = []
        continue
    for name in sorted(dirnames + filenames):
        rel = os.path.join(rel_dir, name)
        if rel == 'lost+found':
            continue  # mke2fs 自己建的目录，原始目录里没有
        st = os.lstat(os.path.join(dirpath, name))
        kind = stat.S_IFMT(st.st_mode)
        extra = ''
        if stat.S_ISREG(kind):
            extra = str(st.st_size)
            groups.setdefault(st.st_ino, []).append(rel)
        elif stat.S_ISLNK(kind):
            extra = '-> ' + os.readlink(os.path.join(dirpath, name))
        elif stat.S_ISCHR(kind) or stat.S_ISBLK(kind):
            extra = f'{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}'
        perm = '' if stat.S_ISLNK(kind) else f'{stat.S_IMODE(st.st_mode):04o}'
        rows.append(f'{rel} {kind >> 12:o} {perm} {st.st_uid}:{st.st_gid} {extra}')
for members in groups.values():
    if len(members) > 1:
        rows.append('硬链接 ' + ' '.join(sorted(members)))
print('\n'.join(sorted(rows)))
PY
}

# 两棵树里普通文件的内容逐个比较（不用 diff -r，它会去读 FIFO 而卡住）。
same_content() {
    python3 - "$1" "$2" <<'PY'
import filecmp, os, stat, sys
a, b = sys.argv[1], sys.argv[2]
bad = []
for dirpath, dirnames, filenames in os.walk(a):
    rel_dir = os.path.relpath(dirpath, a)
    if rel_dir.split('/')[0] in ('tmp', 'dev', 'lost+found'):
        dirnames[:] = []
        continue
    for name in filenames:
        p = os.path.join(dirpath, name)
        if stat.S_ISREG(os.lstat(p).st_mode):
            q = os.path.join(b, os.path.relpath(p, a))
            if not os.path.isfile(q) or not filecmp.cmp(p, q, shallow=False):
                bad.append(os.path.relpath(p, a))
if bad:
    sys.exit('内容不同：' + ' '.join(bad[:10]))
PY
}

stat_of() { debugfs -R "stat \"$1\"" "$image" 2>/dev/null; }
expect_stat() {  # 路径 期望的 stat 片段 说明
    stat_of "$1" | grep -q -- "$2" || { stat_of "$1" | head -n 6 >&2; fail "$3"; }
}

# 1. 原始内容：普通文件、目录、符号链接、硬链接、扩展属性、不同属主、特殊权限、特殊文件。
src="$tmp/src"
mkdir -p "$src"/{etc,usr/bin,usr/lib/old/deep,var/lib/data,var/spool/sticky,var/mail,opt/swap,tmp,dev,boot}
echo original > "$src/etc/keep.conf"
echo change-me > "$src/etc/change.conf"
echo chmod-me > "$src/usr/bin/tool"
echo remove-me > "$src/usr/lib/old/deep/file"
echo hard > "$src/usr/bin/hard1"
ln "$src/usr/bin/hard1" "$src/usr/bin/hard2"
echo three > "$src/usr/bin/h3"
ln "$src/usr/bin/h3" "$src/usr/bin/h4"
ln "$src/usr/bin/h3" "$src/usr/lib/h5"
ln -s keep.conf "$src/etc/link"
ln -s keep.conf "$src/etc/owned-link"
chown -h 5:6 "$src/etc/owned-link"
echo owned > "$src/var/lib/data/owned"
chown 123:456 "$src/var/lib/data/owned"
echo cap > "$src/usr/bin/capped"
python3 -c 'import os,sys; os.setxattr(sys.argv[1], "user.origin", b"image")' "$src/usr/bin/capped"
chmod 0755 "$src/usr/bin/tool"
echo suid > "$src/usr/bin/suid" && chmod 4755 "$src/usr/bin/suid"
echo suid-old > "$src/usr/bin/suid-upd" && chmod 4755 "$src/usr/bin/suid-upd"
echo sgid > "$src/usr/bin/sgid" && chown 0:42 "$src/usr/bin/sgid" && chmod 2755 "$src/usr/bin/sgid"
chmod 1777 "$src/var/spool/sticky"
chown 0:8 "$src/var/mail" && chmod 2775 "$src/var/mail"
echo child > "$src/opt/swap/child"
mkfifo "$src/var/lib/data/fifo0"
mknod "$src/var/lib/data/char0" c 1 3
mkdir -p "$src/srv/with space"
echo spaced > "$src/srv/with space/file one"
image="$tmp/rootfs.ext4"
mke2fs -q -t ext4 -L rootfs -d "$src" "$image" 64M
listing "$src" > "$tmp/src.list"

# 2. 导出：权限、属主、硬链接、特殊文件都要和镜像一致。
root="$tmp/root"
python3 "$delta" export "$image" "$root" "$tmp/export" > "$tmp/export.out" \
    || { cat "$tmp/export.out"; fail "export 失败"; }
listing "$root" > "$tmp/root.list"
diff -u "$tmp/src.list" "$tmp/root.list" || fail "导出的目录树与原始内容不同"
same_content "$src" "$root" || fail "导出的文件内容不同"
python3 "$delta" snapshot "$root" "$tmp/before.json" > /dev/null

# 3. 改动
echo changed > "$root/etc/change.conf.new" && mv "$root/etc/change.conf.new" "$root/etc/change.conf"
chmod 0700 "$root/usr/bin/tool"
rm -rf "$root/usr/lib/old"
mkdir -p "$root/usr/lib/new/sub dir"
head -c 300000 /dev/urandom > "$root/usr/lib/new/sub dir/big.bin"
echo pair > "$root/usr/lib/new/p1" && ln "$root/usr/lib/new/p1" "$root/usr/lib/new/p2"
ln -sfn ../usr/lib/new/p1 "$root/etc/link"
ln -s /usr/lib/new "$root/etc/newlink"
echo x > "$root/var/lib/data/new-owned" && chown 7:8 "$root/var/lib/data/new-owned"
python3 -c 'import os,sys; os.setxattr(sys.argv[1], "user.added", b"yes")' "$root/usr/lib/new/p1"
mkfifo "$root/var/lib/data/fifo"
# 软件包升级替换 setuid 程序：新 inode，权限照旧
echo suid-new > "$root/usr/bin/suid-upd.new" && chmod 4755 "$root/usr/bin/suid-upd.new"
mv "$root/usr/bin/suid-upd.new" "$root/usr/bin/suid-upd"
# 粘滞位、setgid 目录里新建文件，目录本身只改时间
echo spool > "$root/var/spool/sticky/job"
echo mail > "$root/var/mail/root" && chown 0:8 "$root/var/mail/root"
# 原有硬链接中的一个被替换，另一个保持原内容
echo hard-new > "$root/usr/bin/hard2.new" && mv "$root/usr/bin/hard2.new" "$root/usr/bin/hard2"
# 新名字链接到镜像里未改动的文件
ln "$root/etc/keep.conf" "$root/etc/keep-alias"
# 目录换成同名文件，原目录里的内容一起删掉
rm -rf "$root/opt/swap" && echo now-a-file > "$root/opt/swap"
echo spaced-new > "$root/srv/with space/file two"
# 不写回的位置
echo ignored > "$root/tmp/ignored"
mknod "$root/dev/null" c 1 3

python3 "$delta" apply "$root" "$tmp/before.json" "$image" "$tmp/work" > "$tmp/apply.out" \
    || { cat "$tmp/apply.out"; fail "apply 失败"; }
e2fsck -fn "$image" > "$tmp/fsck.log" 2>&1 || { cat "$tmp/fsck.log"; fail "e2fsck 不通过"; }

# 4. 重新导出与预期比较（/tmp、/dev 不写回）
check="$tmp/check"
python3 "$delta" export "$image" "$check" "$tmp/export2" > /dev/null || fail "复查导出失败"
[ ! -e "$check/tmp/ignored" ] && [ ! -e "$check/dev/null" ] || fail "/tmp 或 /dev 下的改动被写回了"
listing "$root" > "$tmp/expected.list"
listing "$check" > "$tmp/actual.list"
diff -u "$tmp/expected.list" "$tmp/actual.list" || fail "写回后的元数据与预期不同"
same_content "$root" "$check" || fail "写回后的文件内容不同"

# 5. 直接读镜像的 inode 再核对一遍关键项，不依赖导出程序
expect_stat /usr/bin/suid 'Mode:  04755' "未改动的 setuid 程序丢了 setuid 位"
expect_stat /usr/bin/suid-upd 'Mode:  04755' "替换后的 setuid 程序权限不对"
expect_stat /usr/bin/sgid 'Mode:  02755' "setgid 程序权限不对"
expect_stat /var/spool/sticky 'Mode:  01777' "粘滞位目录权限不对"
expect_stat /var/mail 'Mode:  02775' "setgid 目录权限不对"
expect_stat /usr/bin/hard1 'Links: 1' "被替换的硬链接，原文件的链接数不对"
expect_stat /usr/bin/hard2 'Links: 1' "被替换的硬链接，新文件的链接数不对"
expect_stat /usr/bin/h3 'Links: 3' "未改动的三个硬链接被拆开"
expect_stat /etc/keep.conf 'Links: 2' "链接到原文件的新名字没有共用 inode"
[ "$(stat_of /etc/keep.conf | sed -n 's/^Inode: \([0-9]*\).*/\1/p')" = \
  "$(stat_of /etc/keep-alias | sed -n 's/^Inode: \([0-9]*\).*/\1/p')" ] || fail "keep-alias 不是 keep.conf 的硬链接"
expect_stat /opt/swap 'Type: regular' "目录换成文件没有写回"
expect_stat /var/lib/data/fifo 'Type: FIFO' "新 FIFO 没写进镜像"
expect_stat /var/lib/data/char0 'Type: character special' "原有设备文件丢了"
expect_stat /etc/owned-link 'User:     5' "符号链接的属主丢了"
expect_stat /usr/bin/capped 'user.origin' "未改动文件的扩展属性丢了"
expect_stat /usr/lib/new/p1 'user.added' "新文件的扩展属性没写入"
expect_stat /usr/lib/new/p1 'Links: 2' "新硬链接的链接数不对"
echo "rootfs_delta 自测通过：$(head -n 1 "$tmp/export.out")；$(tr '\n' ' ' < "$tmp/apply.out")"
