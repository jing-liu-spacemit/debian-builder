#!/usr/bin/env python3
"""rootfs_delta.py - 不挂载，把 ext4 根卷导出成目录，再把目录里的改动写回原镜像。

integrate-image.sh 先用本程序把 rootfs.ext4 导出成目录，在目录里 chroot 安装软件包，
再把“安装前后的差异”写回原镜像。只改动过的文件被重写，其余文件保持原 inode，
所以原镜像里的扩展属性（例如文件能力）、硬链接和设备文件都不受影响。整个过程不需要
loop 设备和挂载权限，在 Studio 实例、板卡和普通（非特权）容器里都能运行。

用法:
  rootfs_delta.py export IMAGE ROOT WORKDIR
      用 debugfs rdump 把 IMAGE 导出到空目录 ROOT，再按镜像逐项补齐 rdump 丢掉的内容：
      setuid/setgid/粘滞位、符号链接属主、硬链接、FIFO、设备文件和套接字。最后与镜像
      逐项核对一遍。WORKDIR 保存 debugfs 命令和输出。
  rootfs_delta.py snapshot ROOT SNAPSHOT
      记录 ROOT 下每个路径的类型、权限、属主、大小、时间和 inode。
  rootfs_delta.py apply ROOT SNAPSHOT IMAGE WORKDIR [--reserve-check]
      对比 ROOT 当前状态和 SNAPSHOT，生成 debugfs 命令写入 IMAGE，逐项读回核对，再把
      整个镜像的目录、权限、属主、大小和硬链接与 ROOT 全量比较一遍。

只比较需要进镜像的内容：/dev、/proc、/sys、/run、/tmp、/var/tmp 下的内容，APT 下载缓存和
软件源索引，以及 /etc/resolv.conf 都不写回，镜像保持原样。

已知限制：没有被改写的文件，如果只是在目录树里删掉了某个扩展属性，这个删除不会写回
（镜像里的扩展属性保持原样）；软件包升级替换的文件按新文件写入，不受影响。
"""
import filecmp
import json
import os
import re
import socket
import stat
import subprocess
import sys

# 这些目录只保留目录本身，内容不比较、不写回。
EXCLUDED_TREES = ('dev', 'proc', 'sys', 'run', 'tmp', 'var/tmp',
                  'var/cache/apt', 'var/lib/apt/lists')
# 这些路径在安装时被临时替换，镜像里保留原样。
EXCLUDED_PATHS = ('etc/resolv.conf',)

TYPE_CODES = {stat.S_IFREG: 'f', stat.S_IFDIR: 'd', stat.S_IFLNK: 'l',
              stat.S_IFIFO: 'p', stat.S_IFCHR: 'c', stat.S_IFBLK: 'b', stat.S_IFSOCK: 's'}
TYPE_BITS = {v: k for k, v in TYPE_CODES.items()}

# debugfs "ls -p" 的输出格式：/inode/模式(八进制)/uid/gid/文件名/大小/，目录的大小为空。
LS_LINE = re.compile(r'^/(\d+)/([0-7]+)/(\d+)/(\d+)/(.*)/(\d*)/$')


def die(message):
    print('错误: ' + message, file=sys.stderr)
    sys.exit(1)


def excluded(rel):
    if rel in EXCLUDED_PATHS:
        return True
    return any(rel == t or rel.startswith(t + '/') for t in EXCLUDED_TREES)


def join(root, rel):
    return os.path.join(root, rel) if rel else root


def entry(path):
    st = os.lstat(path)
    kind = TYPE_CODES.get(stat.S_IFMT(st.st_mode), '?')
    return {
        't': kind,
        'mode': stat.S_IMODE(st.st_mode),
        'uid': st.st_uid,
        'gid': st.st_gid,
        'size': st.st_size if kind == 'f' else 0,
        'mtime': st.st_mtime_ns,
        'ctime': st.st_ctime_ns,
        'ino': st.st_ino,
        'nlink': st.st_nlink,
        'rdev': st.st_rdev if kind in 'cb' else 0,
        'target': os.readlink(path) if kind == 'l' else None,
    }


def scan(root):
    """返回 {相对路径: 属性}；排除目录本身记录在内，但不进入。"""
    result = {}
    stack = ['']
    while stack:
        rel_dir = stack.pop()
        with os.scandir(join(root, rel_dir)) as it:
            for de in it:
                rel = de.name if not rel_dir else rel_dir + '/' + de.name
                info = entry(de.path)
                result[rel] = info
                if info['t'] == 'd' and not excluded(rel):
                    stack.append(rel)
    return result


def tree_dirs(root):
    """目录树里要和镜像比较的目录：根目录和所有不在排除范围内的目录。"""
    dirs = ['']
    stack = ['']
    while stack:
        rel_dir = stack.pop()
        with os.scandir(join(root, rel_dir)) as it:
            for de in it:
                rel = de.name if not rel_dir else rel_dir + '/' + de.name
                if de.is_dir(follow_symlinks=False) and not excluded(rel):
                    dirs.append(rel)
                    stack.append(rel)
    return dirs


def snapshot(root, out):
    data = scan(root)
    with open(out, 'w') as f:
        json.dump(data, f, separators=(',', ':'))
    print(f'已记录 {len(data)} 个路径。')


def unsafe(text):
    return '"' in text or any(ord(c) < 32 for c in text)


def check_name(rel):
    if unsafe(rel):
        die(f'路径 /{rel} 含有双引号或控制字符，debugfs 命令无法安全表示。')
    if os.path.basename(rel).startswith('-'):
        die(f'路径 /{rel} 的文件名以“-”开头，debugfs 会把它当成选项。')


def q(rel):
    return '"/' + rel + '"' if rel else '"/"'


def parent(rel):
    return rel.rsplit('/', 1)[0] if '/' in rel else ''


def depth(rel):
    return rel.count('/')


def debugfs_env():
    return dict(os.environ, DEBUGFS_PAGER='__none__', PAGER='__none__', LANG='C', LC_ALL='C')


def write_script(path, lines):
    # 文件名可能不是合法 UTF-8，用 surrogateescape 原样写出字节。
    with open(path, 'w', encoding='utf-8', errors='surrogateescape') as f:
        f.write('\n'.join(lines) + '\n')


def stderr_errors(text):
    return [line for line in text.splitlines()
            if line.strip() and not re.match(r'^debugfs \d', line)]


def run_debugfs(image, script, log, writable):
    """执行命令脚本，有任何错误输出就停止。返回标准输出的文本。

    标准输出和错误输出分开保存：输出重定向到文件时两者的先后顺序不可靠，解析只用标准输出，
    其中每条命令前都有 debugfs 回显的 "debugfs: 命令" 行。
    """
    args = ['debugfs'] + (['-w'] if writable else []) + ['-f', script, image]
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=debugfs_env())
    out = proc.stdout.decode('utf-8', 'surrogateescape')
    err = proc.stderr.decode('utf-8', 'surrogateescape')
    with open(log, 'w', encoding='utf-8', errors='surrogateescape') as f:
        f.write(out)
    with open(log + '.err', 'w', encoding='utf-8', errors='surrogateescape') as f:
        f.write(err)
    errors = stderr_errors(err)
    if proc.returncode != 0 or errors:
        sys.stderr.write('\n'.join(errors[:40]) + '\n')
        die(f'debugfs 执行出错（{len(errors)} 行错误输出），命令脚本 {script}，输出 {log}。')
    return out


def command_blocks(out, command):
    """把 debugfs -f 的标准输出按命令切开，返回 {命令参数: 输出}，只取指定命令。"""
    blocks = {}
    pattern = re.compile(r'^' + re.escape(command) + r' "/(.*)"$')
    for block in re.split(r'^debugfs: ', out, flags=re.M)[1:]:
        head, _, body = block.partition('\n')
        m = pattern.match(head)
        if m:
            blocks[m.group(1)] = body
    return blocks


def list_image(image, dirs, workdir, name):
    """对镜像里的每个目录执行 ls -p。

    返回 (listing, dots)：listing 是 {目录: {文件名: (inode, 模式, uid, gid, 大小)}}，
    dots 是 {目录: 目录自身的 (inode, 模式, uid, gid, 大小)}，取自 "." 这一项。
    """
    for d in dirs:
        if unsafe(d):
            die(f'目录 /{d} 含有双引号或控制字符，debugfs 命令无法安全表示。')
    script = os.path.join(workdir, name + '.debugfs')
    write_script(script, [f'ls -p {q(d)}' for d in dirs])
    out = run_debugfs(image, script, os.path.join(workdir, name + '.log'), False)
    listing, dots, bad = {}, {}, []
    current = None
    for line in out.splitlines():
        if line.startswith('debugfs: '):
            m = re.match(r'^debugfs: ls -p "/(.*)"$', line)
            current = m.group(1) if m else None
            if current is not None:
                listing[current] = {}
            continue
        if not line.strip():
            continue
        m = LS_LINE.match(line)
        if not m or current is None:
            bad.append(line)
            continue
        ino, mode, uid, gid, fname, size = m.groups()
        if int(ino) == 0:
            continue  # 目录块里的空槽（例如 lost+found 预留的块），不是文件
        value = (int(ino), int(mode, 8), int(uid), int(gid), int(size or 0))
        if fname == '.':
            dots[current] = value
        elif fname != '..':
            listing[current][fname] = value
    if bad:
        sys.stderr.write('\n'.join(bad[:10]) + '\n')
        die(f'无法解析 debugfs ls -p 的 {len(bad)} 行输出，输出 {os.path.join(workdir, name + ".log")}。')
    missing = [d for d in dirs if d not in listing]
    if missing:
        die(f'debugfs 没有列出 {len(missing)} 个目录，例如 /{missing[0]}。')
    return listing, dots


def compare_with_image(root, listing, dots, label):
    """把目录树与镜像的 ls -p 结果逐项比较：文件名、类型、权限、属主、大小和硬链接分组。"""
    problems = []
    image_groups, tree_key = {}, {}
    count = 0
    if '' in dots:
        ino, mode, uid, gid, _ = dots['']
        st = os.lstat(root)
        if stat.S_IMODE(st.st_mode) != mode & 0o7777 or (st.st_uid, st.st_gid) != (uid, gid):
            problems.append(f'/ 权限或属主不同：镜像 {mode & 0o7777:04o} {uid}:{gid}，'
                            f'目录树 {stat.S_IMODE(st.st_mode):04o} {st.st_uid}:{st.st_gid}')
    for d, kids in listing.items():
        try:
            names = set(os.listdir(join(root, d)))
        except OSError as e:
            problems.append(f'/{d} 在目录树里读不出：{e.strerror}')
            continue
        for fname in sorted(set(kids) | names):
            rel = d + '/' + fname if d else fname
            if rel in EXCLUDED_PATHS:
                continue
            img = kids.get(fname)
            path = join(root, rel)
            if img is None:
                if stat.S_ISSOCK(os.lstat(path).st_mode):
                    continue  # 套接字不写进镜像，写回时已经提示过
                problems.append(f'/{rel} 只在目录树里有')
                continue
            if fname not in names:
                problems.append(f'/{rel} 只在镜像里有')
                continue
            count += 1
            ino, mode, uid, gid, size = img
            st = os.lstat(path)
            if stat.S_IFMT(st.st_mode) != stat.S_IFMT(mode):
                problems.append(f'/{rel} 类型不同：镜像 {mode:06o}，目录树 {st.st_mode:06o}')
                continue
            if not stat.S_ISLNK(st.st_mode) and stat.S_IMODE(st.st_mode) != mode & 0o7777:
                problems.append(f'/{rel} 权限不同：镜像 {mode & 0o7777:04o}，目录树 {stat.S_IMODE(st.st_mode):04o}')
            if (st.st_uid, st.st_gid) != (uid, gid):
                problems.append(f'/{rel} 属主不同：镜像 {uid}:{gid}，目录树 {st.st_uid}:{st.st_gid}')
            if stat.S_ISREG(st.st_mode):
                if st.st_size != size:
                    problems.append(f'/{rel} 大小不同：镜像 {size}，目录树 {st.st_size}')
                image_groups.setdefault(ino, []).append(rel)
                tree_key[rel] = (st.st_dev, st.st_ino)
            elif stat.S_ISLNK(st.st_mode) and len(os.readlink(os.fsencode(path))) != size:
                problems.append(f'/{rel} 链接目标长度不同：镜像 {size}，目录树 {len(os.readlink(os.fsencode(path)))}')
    # 硬链接：镜像里同一个 inode 的名字，在目录树里也必须是同一个 inode，反之亦然。
    tree_groups = {}
    for rel, key in tree_key.items():
        tree_groups.setdefault(key, []).append(rel)
    for members in image_groups.values():
        keys = {tree_key[r] for r in members}
        if len(keys) != 1 or len(tree_groups[keys.pop()]) != len(members):
            problems.append('硬链接分组不同：镜像里 ' + '、'.join('/' + r for r in members[:4])
                            + ' 是同一个文件，目录树里不是')
    if len(tree_groups) != len(image_groups) and not problems:
        problems.append(f'硬链接分组数不同：镜像 {len(image_groups)}，目录树 {len(tree_groups)}')
    if problems:
        sys.stderr.write('\n'.join(problems[:40]) + '\n')
        die(f'{label}：目录树与镜像有 {len(problems)} 处不同。')
    return count


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------
def make_socket(path):
    directory, name = os.path.split(path)
    here = os.open('.', os.O_RDONLY)
    try:
        os.chdir(directory)  # 套接字路径长度有限，用相对名绑定
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.bind(name)
        finally:
            s.close()
    finally:
        os.fchdir(here)
        os.close(here)


def device_numbers(image, devices, workdir):
    if not devices:
        return {}
    script = os.path.join(workdir, 'devices.debugfs')
    write_script(script, [f'stat {q(rel)}' for rel in devices])
    out = run_debugfs(image, script, os.path.join(workdir, 'devices.log'), False)
    numbers = {}
    for rel, body in command_blocks(out, 'stat').items():
        m = re.search(r'Device major/minor number: (\d+):(\d+)', body)
        if m:
            numbers[rel] = os.makedev(int(m.group(1)), int(m.group(2)))
    missing = [rel for rel in devices if rel not in numbers]
    if missing:
        die(f'读不出设备文件 /{missing[0]} 的设备号。')
    return numbers


def export(image, root, workdir):
    for path in (root, workdir):
        if unsafe(path):
            die(f'路径 {path} 含有双引号或控制字符，debugfs 命令无法安全表示，请换一个工作目录。')
    os.makedirs(root, exist_ok=True)
    if os.listdir(root):
        die(f'导出目录 {root} 不是空目录。')
    os.makedirs(workdir, exist_ok=True)
    root = os.path.abspath(root)

    script = os.path.join(workdir, 'rdump.debugfs')
    write_script(script, [f'rdump "/" "{root}"'])
    run_debugfs(image, script, os.path.join(workdir, 'rdump.log'), False)

    # rdump 只导出普通文件、目录和符号链接；权限只保留读写执行位，符号链接不设属主，
    # 硬链接导出成各自独立的文件。下面按镜像的 ls -p 逐项补齐。
    listing, dots = list_image(image, tree_dirs(root), workdir, 'export-ls')
    entries = []
    for d, kids in listing.items():
        for fname, value in kids.items():
            rel = d + '/' + fname if d else fname
            if rel not in EXCLUDED_PATHS:
                entries.append((rel, value))
    devices = [rel for rel, v in entries if stat.S_ISCHR(v[1]) or stat.S_ISBLK(v[1])]
    for rel in devices:
        if unsafe(rel):
            die(f'路径 /{rel} 含有双引号或控制字符，debugfs 命令无法安全表示。')
    rdev = device_numbers(image, devices, workdir)

    # 新建名字会改变所在目录的修改时间，先记下来，最后恢复成镜像里的时间。
    touched_dirs = {}

    def remember(rel):
        d = parent(rel)
        if d not in touched_dirs:
            st = os.lstat(join(root, d))
            touched_dirs[d] = (st.st_atime_ns, st.st_mtime_ns)

    groups = {}
    for rel, (ino, mode, uid, gid, size) in entries:
        if stat.S_ISREG(mode):
            groups.setdefault(ino, []).append(rel)
    linked = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        members.sort()
        first = join(root, members[0])
        for other in members[1:]:
            remember(other)
            os.unlink(join(root, other))
            os.link(first, join(root, other))
        linked += 1

    specials = 0
    for rel, (ino, mode, uid, gid, size) in entries:
        kind = stat.S_IFMT(mode)
        if kind not in (stat.S_IFIFO, stat.S_IFCHR, stat.S_IFBLK, stat.S_IFSOCK):
            continue
        path = join(root, rel)
        remember(rel)
        if os.path.lexists(path):
            os.unlink(path)
        if kind == stat.S_IFIFO:
            os.mkfifo(path, 0o600)
        elif kind == stat.S_IFSOCK:
            make_socket(path)
        else:
            os.mknod(path, kind | 0o600, rdev[rel])
        specials += 1

    fixed_mode = fixed_owner = fixed_link = 0
    targets = entries + ([('', dots[''])] if '' in dots else [])
    for rel, (ino, mode, uid, gid, size) in targets:
        path = join(root, rel)
        st = os.lstat(path)
        need_owner = (st.st_uid, st.st_gid) != (uid, gid)
        need_mode = not stat.S_ISLNK(mode) and stat.S_IMODE(st.st_mode) != mode & 0o7777
        if need_owner:
            os.chown(path, uid, gid, follow_symlinks=False)
        # chown 会清掉 setuid/setgid，所以权限放在属主之后设置；符号链接没有自己的权限。
        if not stat.S_ISLNK(mode) and (need_owner or need_mode):
            os.chmod(path, mode & 0o7777)
        if stat.S_ISLNK(mode):
            fixed_link += need_owner
        else:
            fixed_mode += need_mode
            fixed_owner += need_owner
    for d, (atime, mtime) in touched_dirs.items():
        os.utime(join(root, d), ns=(atime, mtime), follow_symlinks=False)

    count = compare_with_image(root, listing, dots, '导出核对')
    # 符号链接属主通常数以万计：rdump 不给符号链接设属主，它们都跟着导出进程和目录走。
    print(f'导出根卷：{count} 项；按镜像补齐权限 {fixed_mode} 项、属主 {fixed_owner} 项、'
          f'符号链接属主 {fixed_link} 项、硬链接 {linked} 组、特殊文件 {specials} 个；与镜像逐项核对一致。')


def fs_info(image):
    out = subprocess.run(['dumpe2fs', '-h', image], capture_output=True, text=True, check=True).stdout
    info = {}
    for key in ('Block size', 'Free blocks', 'Reserved block count', 'Free inodes'):
        m = re.search(r'^' + key + r':\s+(\d+)', out, re.M)
        if not m:
            die(f'无法从 dumpe2fs 读出 {key}。')
        info[key] = int(m.group(1))
    return info


def mib(blocks_count, bs):
    return blocks_count * bs / 2**20


# ---------------------------------------------------------------------------
# 写回
# ---------------------------------------------------------------------------
def apply(root, snapshot_path, image, workdir, reserve_check):
    with open(snapshot_path) as f:
        before = json.load(f)
    after = scan(root)
    os.makedirs(workdir, exist_ok=True)

    removed, created, rewrite, meta_only = [], [], [], []
    for rel, old in before.items():
        if excluded(rel) and rel not in EXCLUDED_TREES:
            continue
        new = after.get(rel)
        if new is None:
            removed.append(rel)
        elif new['t'] != old['t']:
            removed.append(rel)
            created.append(rel)
    for rel, new in after.items():
        if excluded(rel) and rel not in EXCLUDED_TREES:
            continue
        old = before.get(rel)
        if old is None:
            created.append(rel)
            continue
        if old['t'] != new['t'] or rel in EXCLUDED_TREES:
            continue
        same_meta = all(old[k] == new[k] for k in ('mode', 'uid', 'gid'))
        if new['t'] == 'f':
            if old['ino'] != new['ino'] or old['size'] != new['size'] or old['mtime'] != new['mtime']:
                rewrite.append(rel)
            elif old['ctime'] != new['ctime']:
                meta_only.append(rel)  # 内容大概率没变，下面从镜像读回比对后再决定
        elif new['t'] == 'l':
            if old['target'] != new['target'] or old['ino'] != new['ino']:
                rewrite.append(rel)
            elif not same_meta:
                meta_only.append(rel)
        elif new['t'] == 'd':
            if not same_meta or old['mtime'] != new['mtime']:
                meta_only.append(rel)
        elif old['ino'] != new['ino'] or old['rdev'] != new['rdev'] or not same_meta:
            rewrite.append(rel)

    for rel in removed + created + rewrite + meta_only:
        check_name(rel)

    # 只改了元数据的普通文件：从镜像读回内容核对，确实没变才只改属性，保住原有扩展属性。
    candidates = [rel for rel in meta_only if after[rel]['t'] == 'f']
    if candidates:
        cmp_dir = os.path.join(workdir, 'compare')
        os.makedirs(cmp_dir, exist_ok=True)
        script = os.path.join(workdir, 'compare.debugfs')
        write_script(script, [f'dump {q(rel)} "{cmp_dir}/{i}"' for i, rel in enumerate(candidates)])
        run_debugfs(image, script, os.path.join(workdir, 'compare.log'), False)
        for i, rel in enumerate(candidates):
            if not filecmp.cmp(os.path.join(cmp_dir, str(i)), os.path.join(root, rel), shallow=False):
                meta_only.remove(rel)
                rewrite.append(rel)

    # 每个 inode 在目录树里（不含排除目录）有几个名字；写回后镜像里的链接数应与此相同。
    names_by_ino = {}
    for rel, e in after.items():
        if e['t'] == 'f' and not excluded(rel):
            names_by_ino.setdefault(e['ino'], []).append(rel)

    to_write = [r for r in created + rewrite if after[r]['t'] != 'd']
    write_set = set(to_write)
    groups = {}
    for rel in sorted(to_write, key=lambda r: (depth(r), r)):
        if after[rel]['t'] == 'f':
            groups.setdefault(after[rel]['ino'], []).append(rel)
    # 新名字如果是镜像里一个未改动文件的硬链接，直接链接到原 inode，不另写一份。
    anchors = {}
    for ino, members in groups.items():
        for rel in names_by_ino.get(ino, []):
            if rel not in write_set and rel in before and before[rel]['ino'] == ino:
                anchors[ino] = rel
                break

    # 空间预估：写入的块数减去释放的块数，至少要给普通用户保留原有预留块以外的余量。
    info = fs_info(image)
    bs = info['Block size']
    blocks = lambda size: (size + bs - 1) // bs
    need = sum(blocks(after[m[0]]['size']) + 1 for ino, m in groups.items() if ino not in anchors)
    need += sum(1 for r in created if after[r]['t'] == 'd')
    dropped = {}
    for rel in removed + rewrite:
        old = before.get(rel)
        if old and old['t'] == 'f':
            dropped.setdefault(old['ino'], []).append(rel)
    # 一个 inode 的所有名字都被删掉或改写，它的块才会释放。
    freed = sum(blocks(before[names[0]]['size']) for names in dropped.values()
                if len(names) >= before[names[0]]['nlink'])
    net = need - freed
    left = info['Free blocks'] - max(net, 0)
    if left < 0 or (reserve_check and left < info['Reserved block count']):
        die('根卷空间不足：这次要多占 {:.0f} MiB，原镜像只剩 {:.0f} MiB 可用（其中 {:.0f} MiB 为 root 预留）。'
            '用 --grow-rootfs 扩大根卷后重试。'.format(mib(net, bs), mib(info['Free blocks'], bs),
                                              mib(info['Reserved block count'], bs)))
    if info['Free inodes'] < len(created):
        die(f'根卷的空闲 inode 不够：需要 {len(created)}，只剩 {info["Free inodes"]}。')

    # ------------------------------------------------------------------
    # 生成 debugfs 命令：先删，再建目录，再写文件/链接，最后设属性。
    # debugfs 的 rm 会把链接数减一（减到 0 才释放），ln 不改链接数，所以硬链接最后用 sif 设定。
    # ------------------------------------------------------------------
    lines = []
    for rel in sorted(set(removed) | set(rewrite), key=depth, reverse=True):
        old = before[rel]
        lines.append(('rmdir ' if old['t'] == 'd' else 'rm ') + q(rel))
    new_dirs = sorted((r for r in created if after[r]['t'] == 'd'), key=depth)
    for rel in new_dirs:
        lines.append(f'cd {q(parent(rel))}')
        lines.append(f'mkdir "{os.path.basename(rel)}"')

    sockets = []
    for ino, members in groups.items():
        anchor = anchors.get(ino)
        first = members[0]
        if anchor is None:
            lines.append(f'cd {q(parent(first))}')
            lines.append(f'write "{os.path.join(root, first)}" "{os.path.basename(first)}"')
            anchor, rest = first, members[1:]
        else:
            rest = members
        for other in rest:
            lines.append(f'ln {q(anchor)} {q(other)}')
        total = len(names_by_ino[ino])
        if total > 1:
            lines.append(f'sif {q(anchor)} links_count {total}')
    for rel in sorted((r for r in to_write if after[r]['t'] != 'f'), key=depth):
        new = after[rel]
        name = os.path.basename(rel)
        if new['t'] == 's':
            sockets.append(rel)
            continue
        lines.append(f'cd {q(parent(rel))}')
        if new['t'] == 'l':
            target = new['target']
            if unsafe(target):
                die(f'符号链接 /{rel} 的目标含有双引号或控制字符。')
            lines.append(f'symlink "{name}" "{target}"')
        elif new['t'] == 'p':
            lines.append(f'mknod "{name}" p')
        elif new['t'] in 'cb':
            lines.append(f'mknod "{name}" {new["t"]} {os.major(new["rdev"])} {os.minor(new["rdev"])}')
    for rel in sockets:
        print(f'警告: 套接字 /{rel} 不写进镜像（debugfs 不能创建套接字，程序运行时会重新创建）。',
              file=sys.stderr)

    meta_targets = [r for r in created + rewrite + meta_only if after[r]['t'] in TYPE_BITS and after[r]['t'] != 's']
    for rel in sorted(set(meta_targets), key=depth, reverse=True):
        new = after[rel]
        if new['t'] != 'l':
            lines.append(f'sif {q(rel)} mode 0{TYPE_BITS[new["t"]] | new["mode"]:o}')
        lines.append(f'sif {q(rel)} uid {new["uid"]}')
        lines.append(f'sif {q(rel)} gid {new["gid"]}')
        if new['t'] != 'l':
            lines.append(f'sif {q(rel)} mtime @{new["mtime"] // 10**9}')

    xattr_dir = os.path.join(workdir, 'xattr')
    count = 0
    for rel in created + rewrite:
        if after[rel]['t'] not in 'fd':
            continue
        if after[rel]['t'] == 'f' and rel != groups.get(after[rel]['ino'], [rel])[0]:
            continue  # 同一个 inode 的扩展属性只写一次
        for name in os.listxattr(os.path.join(root, rel), follow_symlinks=False):
            os.makedirs(xattr_dir, exist_ok=True)
            value_file = os.path.join(xattr_dir, str(count))
            with open(value_file, 'wb') as f:
                f.write(os.getxattr(os.path.join(root, rel), name, follow_symlinks=False))
            lines.append(f'ea_set -f "{value_file}" {q(rel)} "{name}"')
            count += 1

    script = os.path.join(workdir, 'apply.debugfs')
    write_script(script, lines)
    summary = {'removed': sorted(removed), 'created': sorted(created), 'rewritten': sorted(rewrite),
               'metadata': sorted(meta_only), 'net_bytes': net * bs}
    with open(os.path.join(workdir, 'delta.json'), 'w') as f:
        json.dump(summary, f, indent=1, ensure_ascii=False)
    change = f'净增 {mib(net, bs):.0f} MiB' if net >= 0 else f'净减 {mib(-net, bs):.0f} MiB'
    print(f'写回根卷：删除 {len(removed)}，新建 {len(created)}，重写 {len(rewrite)}，'
          f'只改属性 {len(meta_only)}，{change}。')
    if lines:
        run_debugfs(image, script, os.path.join(workdir, 'apply.log'), True)
    touched = [r for r in created + rewrite + meta_only if after[r]['t'] != 's']
    written = {r for r in to_write if after[r]['t'] == 'f'}
    verify(root, image, workdir, after, removed, touched, names_by_ino, written)
    listing, dots = list_image(image, tree_dirs(root), workdir, 'final-ls')
    total = compare_with_image(root, listing, dots, '全卷核对')
    print(f'全卷核对通过：{len(listing)} 个目录、{total} 项的类型、权限、属主、大小和硬链接与目录树一致。')


STAT_TYPE = {'regular': 'f', 'directory': 'd', 'symlink': 'l', 'FIFO': 'p',
             'character special': 'c', 'block special': 'b'}


def verify(root, image, workdir, after, removed, touched, names_by_ino, written):
    """把写入的每一项从镜像读回，与目录树逐项比较。"""
    vdir = os.path.join(workdir, 'verify')
    os.makedirs(vdir, exist_ok=True)
    script = os.path.join(workdir, 'verify.debugfs')
    files, links, lines = [], [], []
    gone = [rel for rel in removed if rel not in after]
    for rel in gone:
        lines.append(f'stat {q(rel)}')
    for rel in sorted(set(touched)):
        kind = after[rel]['t']
        lines.append(f'stat {q(rel)}')
        if kind == 'f':
            files.append(rel)
            lines.append(f'dump {q(rel)} "{vdir}/f{len(files)}"')
        elif kind == 'l':
            links.append(rel)
            os.makedirs(f'{vdir}/l{len(links)}', exist_ok=True)
            lines.append(f'rdump {q(rel)} "{vdir}/l{len(links)}"')
    write_script(script, lines)
    log = os.path.join(workdir, 'verify.log')
    # 已删除路径的 stat 会在错误输出里报“找不到”，这是预期的，所以这里不按错误输出判断。
    proc = subprocess.run(['debugfs', '-f', script, image], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=debugfs_env())
    out = proc.stdout.decode('utf-8', 'surrogateescape')
    with open(log, 'w', encoding='utf-8', errors='surrogateescape') as f:
        f.write(out)
    with open(log + '.err', 'wb') as f:
        f.write(proc.stderr)
    if proc.returncode != 0:
        die(f'读回核对时 debugfs 失败，输出 {log}。')
    stats = command_blocks(out, 'stat')
    problems = []
    for rel in gone:
        # 找不到（包括上级目录已变成文件）时，标准输出里没有 inode 信息。
        if rel not in stats:
            problems.append(f'/{rel} 没有读回结果')
        elif 'Type:' in stats[rel]:
            problems.append(f'/{rel} 应已删除')
    for rel in sorted(set(touched)):
        new = after[rel]
        out_rel = stats.get(rel, '')
        m = re.search(r'Type: (.+?)\s+Mode:\s+(\d+)', out_rel)
        u = re.search(r'User:\s+(\d+)\s+Group:\s+(\d+)', out_rel)
        if not m or not u:
            problems.append(f'/{rel} 读不到')
            continue
        if STAT_TYPE.get(m.group(1).strip()) != new['t']:
            problems.append(f'/{rel} 类型不对：{m.group(1).strip()}')
        if new['t'] != 'l' and int(m.group(2), 8) != new['mode']:
            problems.append(f'/{rel} 权限 {m.group(2)}，应为 {new["mode"]:04o}')
        if (int(u.group(1)), int(u.group(2))) != (new['uid'], new['gid']):
            problems.append(f'/{rel} 属主 {u.group(1)}:{u.group(2)}，应为 {new["uid"]}:{new["gid"]}')
        if rel in written:  # 新写入的 inode 由本程序设定链接数
            n = re.search(r'Links:\s+(\d+)', out_rel)
            expected = len(names_by_ino.get(new['ino'], [rel]))
            if not n or int(n.group(1)) != expected:
                problems.append(f'/{rel} 链接数 {n.group(1) if n else "?"}，应为 {expected}')
    for i, rel in enumerate(files, 1):
        dumped = f'{vdir}/f{i}'
        if not os.path.exists(dumped) or not filecmp.cmp(dumped, os.path.join(root, rel), shallow=False):
            problems.append(f'/{rel} 内容不一致')
    for i, rel in enumerate(links, 1):
        dumped = os.path.join(f'{vdir}/l{i}', os.path.basename(rel))
        if not os.path.islink(dumped) or os.readlink(dumped) != after[rel]['target']:
            problems.append(f'/{rel} 链接目标不一致')
    if problems:
        sys.stderr.write('\n'.join(problems[:40]) + '\n')
        die(f'写回后读回核对发现 {len(problems)} 处不一致，debugfs 输出 {log}。')
    print(f'读回核对通过：{len(files)} 个文件、{len(links)} 个链接、{len(set(touched))} 项属性。')


def main(argv):
    if len(argv) == 4 and argv[0] == 'export':
        export(argv[1], argv[2], argv[3])
    elif len(argv) == 3 and argv[0] == 'snapshot':
        snapshot(argv[1], argv[2])
    elif len(argv) in (5, 6) and argv[0] == 'apply' and argv[5:] in ([], ['--reserve-check']):
        apply(argv[1], argv[2], argv[3], argv[4], argv[5:] == ['--reserve-check'])
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == '__main__':
    main(sys.argv[1:])
