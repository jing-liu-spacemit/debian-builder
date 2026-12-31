#!/usr/bin/env python3
"""new-board-layer.py - 为自己设计的 K3/K1 板子生成内核补丁层。

给出板子的设备树源文件（.dts），脚本生成一个补丁层目录，交给 build-kernel.sh --layer 使用：

  <补丁层>/layer.json                         补丁层名称、版本后缀、维护人
  <补丁层>/linux/<芯片>/board-<板名>.patch    源码补丁：加入 .dts，并在 Makefile 里登记 .dtb
  <补丁层>/linux/<芯片>/debian/board-<板名>.patch
                                               打包补丁：把新 .dtb 封装进内核镜像，K3 同时
                                               登记固件的 model 字符串；可选追加内核配置

为什么要改打包：K3/K1 的内核镜像（vmlinux）在构建时用 stubble 把设备树封装进去，启动时
按固件报告的板型选用。只把 .dts 加进源码，.dtb 会装到 /usr/lib/linux-image-*/spacemit/，
但启动时不会被选中，内核会改用固件自带的设备树。

设备树不能用正则或自己写的扫描器去读：条件编译、宏、BOM、文件编码和不同的 #include 写法
都会让文本分析给出错误结果。脚本改用内核构建本身的工具链：先用 gcc -E（没有 gcc 时用
cpp）按内核的预处理参数展开，再用 dtc 编译，并从编出的 .dtb 里读 model 和 compatible。
因此需要 gcc 或 cpp，以及 dtc（Debian 包名 gcc 或 cpp、device-tree-compiler）。

用法见 --help。生成的补丁层可以直接提交到你自己的仓库里长期维护。
"""
import argparse
import atexit
import difflib
import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path, PurePosixPath

PACKAGING = Path(__file__).resolve().parent
DTS_DIR = 'arch/riscv/boot/dts/spacemit'

# 补丁层里的文件名会原样写进统一 diff 的文件头，GNU patch/quilt 按空白截断路径，
# 所以只允许这些字符。板名沿用更严格的规则，见 main()。
SAFE_COMPONENT = re.compile(r'[A-Za-z0-9._+@-]+')
# 文件名系统通常限 255 字节；留出余量给 board-<slug>.patch 之类派生名字。
MAX_COMPONENT_BYTES = 200

SOC = {
    'k3': {
        'config_fragment': 'debian/config.local/riscv64/config.k3-uefi',
        'reference_dtb': 'k3-pico-itx.dtb',
        'flavour': 'k3-uefi',
    },
    'k1': {
        'config_fragment': 'debian/config/riscv64/config.k1',
        'reference_dtb': 'k1-x_MUSE-Pi-Pro.dtb',
        'flavour': 'k1',
    },
}


def die(message):
    print('错误: ' + message, file=sys.stderr)
    sys.exit(1)


class ToolError(Exception):
    """工具失败但调用方还想尝试另一种文件映射时使用，最终仍会以 die() 结束。"""


def _error_text(error):
    """把 OSError 转成一句人能读懂的原因，避免把完整 traceback 抛给用户。"""
    return getattr(error, 'strerror', None) or str(error) or '未知的输入输出错误'


def read_bytes_checked(path, what, hint):
    """读取用户输入或内核文件；权限等问题统一转成中文错误和下一步。"""
    # 选项名前面留一个空格，读起来是“无法读取 --dts 指定的文件”。
    label = (' ' + what) if what.startswith('--') else what
    try:
        return Path(path).read_bytes()
    except OSError as error:
        die(f'无法读取{label} {path}：{_error_text(error)}。{hint}')


def resolve_checked(path, what, hint):
    """解析绝对路径；符号链接成环等情况也要给出中文提示，不能抛 traceback。"""
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError) as error:
        die(f'无法解析{what} {path} 的路径：{error}。{hint}')


def info(message):
    print(message)


def decode(body):
    """把文件内容解成文本，保留无法解码的字节（写回时用 surrogateescape 原样还原）。"""
    return body.decode('utf-8', 'surrogateescape')


def encode(text):
    return text.encode('utf-8', 'surrogateescape')


def check_component(name, what):
    """检查一个文件名（路径的一段）能否安全地写进补丁和内核源码树。"""
    if not name or name in ('.', '..') or not SAFE_COMPONENT.fullmatch(name):
        die(f'{what}「{name}」含有补丁格式不能携带的字符。'
            f'统一 diff 的文件头按空白截断，GNU patch/quilt 会把路径写错。'
            f'请只使用字母、数字和 _ . + - @（子目录用 / 分隔），并同步修改引用它的 #include。')
    length = len(os.fsencode(name))
    if length > MAX_COMPONENT_BYTES:
        die(f'{what}「{name}」太长（{length} 字节）。'
            f'本工具要求路径的每一段不超过 {MAX_COMPONENT_BYTES} 字节，'
            f'给 board-<板名>.patch 这类派生文件名留出余量。请缩短这个名字。')


def check_target_path(rel, source):
    """目标相对路径的每一段都要能出现在 diff 文件头里，并且长度不超限。"""
    parts = rel.split('/')
    for part in parts:
        if not part:
            die(f'本地文件 {source} 在补丁层里的目标路径 {rel} 有空目录名。请调整文件名。')
        check_component(part, f'本地文件 {source} 的目标路径中的一段')


# ---------------------------------------------------------------------------
# 临时目录：原始源码包只解出预处理需要的一小部分，编译中间文件也放在这里，退出时删除。
# GCC 的 -Wp,-MMD,<路径> 会被逗号拆开，dtc 的依赖文件不转义空白，make 规则用冒号分隔
# 目标，GCC 还会转义 $ 和反斜杠。所以工作目录的路径只接受明确安全的字符，不能直接
# 沿用任意 TMPDIR。
# ---------------------------------------------------------------------------
_TEMP_ROOT = None
_WORK_COUNTER = 0


def _safe_temp_base():
    for candidate in (tempfile.gettempdir(), '/tmp', '/var/tmp'):
        try:
            path = Path(candidate).resolve()
        except (OSError, RuntimeError):
            continue
        if not path.is_dir() or not os.access(path, os.W_OK):
            continue
        # 依赖文件按空白分隔，GCC 的 -Wp,-MMD 按逗号拆参数，make 规则按冒号分目标，
        # $ 和反斜杠会被 GCC 转义。只接受明确安全的字符，其余候选一律跳过。
        if not re.fullmatch(r'[A-Za-z0-9_./+-]+', str(path)):
            continue
        return path
    die('找不到可写的临时目录：TMPDIR 和 /tmp、/var/tmp 要么不可写，'
        '要么路径里含有字母、数字、_ . / + - 之外的字符。'
        '请把 TMPDIR 设成这样的可写目录（例如 /tmp）后重试。')


def _temp_root():
    global _TEMP_ROOT
    if _TEMP_ROOT is None:
        try:
            _TEMP_ROOT = Path(tempfile.mkdtemp(
                prefix='new-board-layer-', dir=_safe_temp_base()))
        except OSError as error:
            die(f'无法创建临时工作目录：{_error_text(error)}。'
                f'请检查 TMPDIR 的权限和磁盘空间，或把 TMPDIR 设成可写的 /tmp 后重试。')
        atexit.register(shutil.rmtree, _TEMP_ROOT, ignore_errors=True)
    return _TEMP_ROOT


def _workdir(prefix='work'):
    """每次调用建一个新的工作目录，避免同一次运行里多次生成补丁层时互相覆盖。

    目录名只由本脚本生成，不拼接内核 .dts 文件名（它可能含逗号或空格）。
    """
    global _WORK_COUNTER
    _WORK_COUNTER += 1
    clean = re.sub(r'[^a-z0-9-]+', '-', prefix.lower()).strip('-') or 'work'
    try:
        return Path(tempfile.mkdtemp(prefix=f'{clean}-{_WORK_COUNTER}-', dir=_temp_root()))
    except OSError as error:
        die(f'无法创建临时工作目录：{_error_text(error)}。'
            f'请检查临时目录的权限和磁盘空间后重试。')



# ---------------------------------------------------------------------------
# 工具链：与内核构建一致，gcc -E（或 cpp）展开，dtc 编译。
# ---------------------------------------------------------------------------
def find_tools():
    gcc = shutil.which('gcc')
    cpp = shutil.which('cpp')
    if gcc:
        preprocessor = [gcc, '-E']
    elif cpp:
        preprocessor = [cpp, '-E']
    else:
        die('找不到 C 预处理器 gcc 或 cpp，无法像内核构建那样展开设备树。'
            '请安装 gcc 或 cpp 软件包（Debian/Ubuntu 包名 gcc 或 cpp），'
            '或使用 packaging/Dockerfile 描述的 Debian 13 环境。')
    dtc = shutil.which('dtc')
    if not dtc:
        die('找不到设备树编译器 dtc，无法像内核构建那样编译设备树。'
            '请安装 device-tree-compiler 软件包（Debian/Ubuntu 包名 device-tree-compiler），'
            '或使用 packaging/Dockerfile 描述的 Debian 13 环境。')
    return preprocessor, dtc


def _run_tool(command, tool, action, hint, error_hook=None, soft=False):
    try:
        result = subprocess.run([str(item) for item in command],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as error:
        die(f'无法运行工具 {command[0]}：{_error_text(error)}。'
            f'请检查它是否是当前系统能执行的程序（架构正确、有执行权限、'
            f'不是损坏的包装脚本），或安装/换用正常的 {tool} 后重试。')
    if result.returncode != 0:
        detail = result.stderr.decode('utf-8', 'replace').strip() or '（工具没有输出）'
        # 先让调用方把“内核里已有同名目录”这类路径问题讲清楚，不要用 gcc/dtc 的
        # 报错去误导用户。
        if error_hook is not None:
            special = error_hook(detail)
            if special:
                if soft:
                    raise ToolError(special)
                die(special)
        message = f'{action}。\n{tool} 的错误输出：\n{detail}\n{hint}'
        if soft:
            raise ToolError(message)
        die(message)


def _run_preprocessor(preprocessor, source, include_prefixes, dep_file, output,
                      action, hint, error_hook=None, soft=False):
    # 参数与内核 scripts/Makefile.dtbs 的 dtc_cpp_flags 一致。dep_file 由
    # _workdir() 生成，路径只含安全字符，-Wp,-MMD,<路径> 不会被 GCC 拆成多个
    # 参数，依赖文件也不会被错误地按空白或冒号切分。
    command = list(preprocessor) + [
        '-Wp,-MMD,' + str(dep_file), '-nostdinc',
        '-I', str(include_prefixes), '-undef', '-D__DTS__',
        '-x', 'assembler-with-cpp', '-o', str(output), str(source)]
    _run_tool(command, Path(preprocessor[0]).name, action, hint, error_hook, soft)


def _run_dtc(dtc, source, output, include_dirs, dep_file, action, hint, error_hook=None,
             soft=False):
    # 参数与内核 scripts/Makefile.dtbs 一致：-b 0，-i 依次是板子目录和
    # include-prefixes，-d 记录 dtc 自己的 /include/ 依赖。
    # 内核还会传一组 -Wno-... 警告开关；这里不传：它们只压警告，不改变编出的
    # .dtb，而较老的 dtc（例如 Ubuntu 22.04 的 1.6.1）不认识其中一些检查名
    # （-Wno-interrupt_map 会直接报错）。include 查找顺序才是必须一致的部分。
    command = [dtc, '-o', str(output), '-b', '0']
    for directory in dict.fromkeys(str(item) for item in include_dirs):
        command += ['-i', directory]
    command += ['-d', str(dep_file), str(source)]
    _run_tool(command, 'dtc', action, hint, error_hook, soft)


# ---------------------------------------------------------------------------
# 内核输入：--source-tree，或从原始源码包里只解出设备树预处理需要的文件。
# ---------------------------------------------------------------------------
KERNEL_INPUT_PATHS = (
    'arch/riscv/boot/dts/',
    'include/dt-bindings/',
    'scripts/dtc/include-prefixes',
    # include/dt-bindings/input/linux-event-codes.h 是指向这里的符号链接。
    'include/uapi/linux/input-event-codes.h',
)


class KernelInputs:
    def __init__(self, root, origin, hint):
        self.root = Path(root).resolve()
        self.spacemit = self.root / DTS_DIR
        self.include_prefixes = self.root / 'scripts/dtc/include-prefixes'
        self.dt_bindings = self.root / 'include/dt-bindings'
        for rel, path in ((DTS_DIR, self.spacemit),
                          ('scripts/dtc/include-prefixes', self.include_prefixes),
                          ('include/dt-bindings', self.dt_bindings)):
            if not path.is_dir():
                die(f'{origin}没有 {rel}/，无法按内核构建的方式预处理设备树。{hint}')

    def is_kernel_file(self, path):
        """path 是内核源码树里的文件时返回真；符号链接按解析后的位置判断。"""
        try:
            Path(path).resolve().relative_to(self.root)
            return True
        except ValueError:
            return False

    def read_bytes(self, rel):
        path = self.root / rel
        try:
            is_file = path.is_file()
        except OSError:
            is_file = False
        if not is_file:
            die(f'内核源码里没有 {rel}。请检查 --source-tree 或原始源码包是否完整。')
        return read_bytes_checked(
            path, f'内核源码里的 {rel}',
            '请检查文件权限，或重新准备内核源码目录'
            '（packaging/build-package.sh linux <芯片> --prepare-only）。')


def _wanted_member(rel):
    for wanted in KERNEL_INPUT_PATHS:
        base = wanted.rstrip('/')
        if rel == base or rel.startswith(base + '/'):
            return True
    return False


def _extract_kernel_inputs(tarball, sources):
    """从原始源码包里只解出设备树预处理需要的文件，避免展开几百 MiB 的整棵树。"""
    top = f'{sources["source"]}-{sources["upstream_version"]}/'
    destination = _workdir('kernel-inputs')
    with tarfile.open(tarball) as tar:
        for member in tar:
            name = member.name
            if not name.startswith(top):
                continue
            rel = name[len(top):]
            if not rel or not _wanted_member(rel):
                continue
            norm = posixpath.normpath(rel)
            if posixpath.isabs(rel) or norm == '..' or norm.startswith('../'):
                die(f'原始源码包里有异常路径 {name}，拒绝解包。请确认原始源码包来源。')
            target = destination / norm
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if member.issym():
                link = member.linkname
                resolved = posixpath.normpath(posixpath.join(posixpath.dirname(norm), link))
                if posixpath.isabs(link) or resolved == '..' or resolved.startswith('../'):
                    continue  # 不安全的符号链接，内核构建也用不到
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.is_symlink() or target.exists():
                    target.unlink()
                os.symlink(link, target)
                continue
            if member.isfile():
                source = tar.extractfile(member)
                if source is None:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with source, open(target, 'wb') as output:
                    shutil.copyfileobj(source, output)
    return KernelInputs(
        destination, '解包后的原始源码包里',
        '源码包结构与预期不符，请确认 sources.json 的 upstream_version 与原始源码包一致。')


def kernel_inputs(args, sources):
    if args.source_tree:
        return KernelInputs(
            args.source_tree, f'--source-tree {args.source_tree} 里',
            f'请用 packaging/build-package.sh linux {args.soc} --prepare-only 准备好的完整源码目录，'
            '或者不传 --source-tree，让脚本读取原始源码包。')
    if args.bsp_tag:
        # Use the same tag checks and cache as the kernel build. Only the
        # device tree inputs are needed to generate a new board layer.
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(PACKAGING / 'lib'))
        import bsp
        try:
            selected = bsp.resolve(args, sources['upstream_version'])
            sources['debian_revision'] += selected['source_suffix']
            tarball = _workdir('tag') / 'device-trees.tar'
            prefix = f'{sources["source"]}-{sources["upstream_version"]}/'
            subprocess.run(['git', '--no-replace-objects', '-C', selected['main_repo'], 'archive',
                            '--format=tar', '--output', tarball, '--prefix', prefix, selected['source_commit'],
                            '--', *KERNEL_INPUT_PATHS], check=True)
            return _extract_kernel_inputs(tarball, sources)
        except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as error:
            die(f'无法读取指定标签的设备树 / Cannot read device trees from {args.bsp_tag}: {error}')
    tarball = orig_tarball(sources, offline=args.offline)
    try:
        return _extract_kernel_inputs(tarball, sources)
    except (OSError, tarfile.TarError) as error:
        die(f'无法读取原始源码包 {tarball}：{_error_text(error)}。'
            f'请删除缓存里的这个文件后重试（脚本会重新获取），'
            f'或用 --source-tree 指定已准备好的内核源码目录。')


# ---------------------------------------------------------------------------
# 依赖文件：cpp 的 -Wp,-MMD 和 dtc 的 -d 都写成 make 规则，这里逐项取出来。
# ---------------------------------------------------------------------------
def _parse_depfile(path):
    try:
        data = Path(path).read_bytes()
    except OSError as error:
        die(f'无法读取设备树依赖文件 {path}：{_error_text(error)}。'
            f'这是工具自己的临时文件，请确认临时目录可写、磁盘空间充足；'
            f'如果问题持续，请把完整错误反馈给维护者。')
    data = re.sub(rb'\\\r?\n', b'', data)
    index, length = 0, len(data)
    # 跳过“目标:”，只取依赖。依赖路径里的转义冒号不算分隔符；只有后面紧跟空白
    # 或位于文件末尾的冒号才是 make 规则的目标/依赖分隔符。这样即使目标路径里
    # 意外带冒号，也不会把路径尾巴误当成依赖文件。
    while index < length:
        char = data[index]
        if char == 0x5C:
            index += 2
            continue
        if char == 0x3A and (index + 1 >= length
                             or data[index + 1] in (0x20, 0x09, 0x0A, 0x0D)):
            index += 1
            break
        index += 1
    dependencies = []
    current = bytearray()
    while index < length:
        char = data[index]
        if char == 0x5C and index + 1 < length:
            current.append(data[index + 1])
            index += 2
        elif char in (0x20, 0x09, 0x0A, 0x0D):
            if current:
                dependencies.append(os.fsdecode(bytes(current)))
                current.clear()
            index += 1
        else:
            current.append(char)
            index += 1
    if current:
        dependencies.append(os.fsdecode(bytes(current)))
    return dependencies


def _dependency_paths(dep_file):
    result = []
    for raw in _parse_depfile(dep_file):
        path = Path(raw)
        if not path.is_absolute():
            path = Path.cwd() / path
        result.append(Path(os.path.normpath(str(path))))
    return result


def _copy_tree(source, destination, symlinks=True):
    """复制内核文件；失败时指出第一个有问题的文件，而不是打印 Python 元组列表。"""
    try:
        shutil.copytree(source, destination, symlinks=symlinks)
    except (shutil.Error, OSError) as error:
        first = (error.args[0][0] if isinstance(error, shutil.Error) and error.args
                 and isinstance(error.args[0], list) and error.args[0] else None)
        if first:
            path, _, why = first
            text = str(why)
            cause = ('当前用户没有读权限' if 'Errno 13' in text else '文件已经不存在'
                     if 'Errno 2' in text else '符号链接成环' if 'Errno 40' in text else text)
            die(f'无法读取内核源码里的 {path}：{cause}。'
                f'请修正这个文件的权限，或用当前用户重新准备内核源码目录'
                f'（packaging/build-package.sh linux <芯片> --prepare-only）。')
        die(f'无法准备设备树编译所需的临时源码树：{_error_text(error)}'
            f'（{getattr(error, "filename", None) or source}）。'
            f'请检查内核源码目录和临时目录的权限与空间。')


def _staging_tree(kernel, staging):
    """按内核源码树的形状准备临时树；发现阶段和正式编译都从这里开始。"""
    spacemit = staging / DTS_DIR
    _copy_tree(kernel.spacemit, spacemit)
    _copy_tree(kernel.include_prefixes, staging / 'scripts/dtc/include-prefixes')
    # 解引用 dt-bindings 里的符号链接，避免临时树缺少 include/uapi 下的目标文件。
    _copy_tree(kernel.dt_bindings, staging / 'include/dt-bindings', symlinks=False)
    return spacemit


def _resolved(path):
    """能解析到实际存在的文件或目录时返回真实路径；成环、悬空或无法 stat 时返回 None。"""
    try:
        real = Path(path).resolve()
        return real if real.exists() else None
    except (OSError, RuntimeError):
        return None


def _replace_with_symlink(source, destination):
    try:
        target = source.resolve()
        if os.path.lexists(destination):
            if destination.is_dir() and not destination.is_symlink():
                shutil.rmtree(destination)
            else:
                destination.unlink()
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(str(target), destination)
    except (OSError, RuntimeError) as error:
        die(f'无法在临时源码树里链接 {source}：{error}。'
            f'请检查路径里的符号链接是否成环、临时目录的权限和磁盘空间，'
            f'或把它换成普通文件后重试。')


def _overlay_parent_dirs(spacemit, rel, source, conflicts):
    """在临时树里建出目标路径的父目录；父路径在内核里是普通文件时记为冲突。"""
    current = spacemit
    for part in PurePosixPath(rel).parent.parts:
        if part in ('', '.'):
            continue
        current = current / part
        if os.path.lexists(current):
            if current.is_symlink() or not current.is_dir():
                conflicts.append((rel, source, 'parent'))
                return False
        else:
            try:
                current.mkdir()
            except OSError:
                conflicts.append((rel, source, 'parent'))
                return False
    return True


def _overlay_board_tree(spacemit, board_dir, skip_reals, local_map, conflicts, symlink_dirs):
    """把 .dts 所在目录树铺到临时树的 spacemit/ 上，模拟“放进内核之后”的布局。

    这样 sub/helper.dtsi 里的 ../k3-camera.dtsi 会像正式构建那样解析到 spacemit/
    里的内核文件。文件用符号链接，不复制内容。--include 文件在 keep_relative 模式
    下保留 .dts 目录里的相对位置，其余情况按“放到顶层”的规则单独铺，保证发现阶段
    和正式阶段的映射一致。符号链接子目录只链接、不遍历，它里面的文件无法写进补丁，
    记为 symlink_dirs，等编译收集到依赖时再明确拒绝。
    """
    for root, dirs, files in os.walk(board_dir):
        root_path = Path(root)
        rel_dir = root_path.relative_to(board_dir)
        # 版本库和字节码目录与设备树无关，跳过以免在无关的大目录里长时间遍历。
        dirs[:] = [name for name in dirs
                   if name not in ('.git', '.hg', '.svn', '__pycache__')]
        for name in list(dirs):
            source = root_path / name
            if not source.is_symlink():
                continue
            dirs.remove(name)
            # 成环、悬空或不可读的目录项先跳过。板子真的依赖它时，cpp/dtc 会指出
            # 缺少的文件，不影响与它无关的板子。
            if _resolved(source) is None:
                continue
            rel = (rel_dir / name).as_posix()
            destination = spacemit / rel
            if (os.path.lexists(destination) and destination.is_dir()
                    and not destination.is_symlink()):
                # 内核里有同名的真目录。正式构建时这个名字指向内核的目录，所以不替换，
                # 让发现阶段看到和正式构建相同的结果；板子用到这里的文件时一样要拒绝。
                conflicts.append((rel, source, 'symlink-dir'))
            else:
                _replace_with_symlink(source, destination)
            symlink_dirs.add(rel)
        for name in files:
            source = root_path / name
            real = _resolved(source)
            if real is None:
                continue
            if real in skip_reals:
                continue
            rel = (rel_dir / name).as_posix()
            if not _overlay_parent_dirs(spacemit, rel, source, conflicts):
                continue
            destination = spacemit / rel
            if (os.path.lexists(destination) and destination.is_dir()
                    and not destination.is_symlink()):
                conflicts.append((rel, source, 'target-dir'))
                continue
            _replace_with_symlink(source, destination)
            local_map[rel] = (source, rel, real)


def _conflict_message(rel, source, kind):
    if kind == 'symlink-dir':
        return (f'板级目录里的符号链接子目录 {source} 与内核里的 {DTS_DIR}/{rel} 目录同名。'
                f'补丁层不能新建目录链接，正式构建时这个名字指向内核的目录。'
                f'请把需要的文件复制到一个不与内核目录同名的普通子目录里，并同步修改 #include。')
    if kind == 'target-dir':
        return (f'本地文件 {source} 要放到 {DTS_DIR}/{rel}，但内核源码里这个路径已经存在，'
                f'而且不是普通文件（是目录或符号链接）。GNU patch 不能替换它。'
                f'请给本地文件改名，并同步修改引用它的 #include。')
    parent = posixpath.dirname(rel)
    where = f'{DTS_DIR}/{parent}' if parent else DTS_DIR
    return (f'本地文件 {source} 要放到 {DTS_DIR}/{rel}，但内核源码里 {where} 已经存在，'
            f'而且不是普通目录（是文件或符号链接），不能作为它的父目录。'
            f'请给本地文件或所在的子目录改名，并同步修改 #include。')


def _conflict_hook(conflicts):
    """gcc/dtc 报错时，如果正好撞上内核里已有的路径，用中文把冲突讲清楚。"""
    if not conflicts:
        return None

    def hook(detail):
        for rel, source, kind in conflicts:
            if posixpath.basename(rel) in detail or rel in detail:
                return _conflict_message(rel, source, kind)
        return None
    return hook


def _under(path, directory):
    try:
        path.relative_to(directory)
        return True
    except ValueError:
        return False


def _discover_once(kernel, preprocessor, dtc, board, explicit, keep_relative, soft):
    """按一种 --include 映射搭临时树并编译一次。

    keep_relative=True：--include 文件如果本来就在 .dts 目录下，保持在原相对路径，
    只在原地覆盖到临时树里；不在 .dts 目录下的放到顶层。
    keep_relative=False：所有 --include 文件都按约定放到 spacemit/ 顶层。
    """
    work = _workdir('discovery')
    staging = work / 'tree'
    spacemit = _staging_tree(kernel, staging)
    board_dir = board.parent

    skip_reals = ({real for _, real in explicit} if not keep_relative
                  else {real for _, real in explicit if not _under(real, board_dir)})

    conflicts = []
    local_map = {}
    symlink_dirs = set()
    _overlay_board_tree(spacemit, board_dir, skip_reals, local_map, conflicts, symlink_dirs)
    _replace_with_symlink(board, spacemit / board.name)

    # 先按本次尝试的映射规则算出每个 --include 的目标名，再统一查冲突。保留
    # 相对路径时，本来就在 .dts 目录里的文件已经随目录树铺进临时树；不能因为
    # 两个文件在不同子目录里同名就提前拒绝，它们的目标路径并不相同。
    outside = {}
    for include, real in explicit:
        if keep_relative and _under(real, board_dir):
            continue  # 已在 board_dir 的目录树里，保持原相对路径
        name = include.name
        if name in outside and outside[name][1] != real:
            die(f'两个不同的 --include 文件都要放到 {DTS_DIR}/{name}：'
                f'{outside[name][0]} 和 {include}。请给其中一个改名，'
                f'并同步修改引用它的 #include。')
        outside[name] = (include, real)
    for name, (include, real) in outside.items():
        if name in local_map and local_map[name][2] != real:
            die(f'两个不同的本地文件都要放到 {DTS_DIR}/{name}：'
                f'{local_map[name][0]} 和 {include}。请给其中一个改名，'
                f'并同步修改引用它的 #include。')
        _replace_with_symlink(include, spacemit / name)
        local_map[name] = (include, name, real)

    hook = _conflict_hook(conflicts)
    cpp_dep = work / 'cpp.dep'
    preprocessed = work / 'board.dts.tmp'
    _run_preprocessor(
        preprocessor, spacemit / board.name, staging / 'scripts/dtc/include-prefixes',
        cpp_dep, preprocessed,
        f'无法预处理板级设备树 {board}',
        '请按上面的提示修改 .dts 或它引用的文件后重试。'
        '文件要放在 .dts 旁边（子目录会保留）或用 --include 给出。'
        '如果 .dts 用 #include <dt-bindings/...> 引入了内核里没有的头文件，'
        '--include 不会把它加到 <> 的搜索路径；请改成相对路径写法 '
        '#include "文件名"（文件放在 .dts 旁边），或另外提供补丁。',
        hook, soft)
    dtc_dep = work / 'dtc.dep'
    dtb = work / 'board.dtb'
    _run_dtc(
        dtc, preprocessed, dtb, [spacemit, staging / 'scripts/dtc/include-prefixes'],
        dtc_dep,
        f'无法编译板级设备树 {board}',
        '请按上面的提示修改 .dts 或它引用的文件后重试。',
        hook, soft)
    dependencies = _dependency_paths(cpp_dep) + _dependency_paths(dtc_dep)
    return dependencies, preprocessed, staging, local_map, symlink_dirs


def discovery_dependencies(kernel, preprocessor, dtc, board, include_files):
    """在按正式布局搭好的临时树里展开并编译，收集板子真正用到的文件。

    临时树 = 内核 spacemit 目录 + 板子所在目录树（保持相对路径），所以子目录里的
    ../ 引用和子目录 include 都按正式构建的位置解析。--include 文件有两种合理写法：
    放在 .dts 目录里的文件，既可能被写成 "sub/x.dtsi"（保持相对路径），也可能被
    写成 "x.dtsi"（放到顶层）。先按保持相对路径试一次，失败再按顶层映射试一次，
    只有两次都不行才报错。最终通过编译的那种映射会原样用于正式阶段，保证一致。
    """
    explicit = []
    for include in include_files:
        real = include.resolve()
        if real != board:
            explicit.append((include, real))

    has_relative_include = any(_under(real, board.parent) for _, real in explicit)

    if has_relative_include:
        try:
            return _discover_once(kernel, preprocessor, dtc, board, explicit, True, True)
        except ToolError:
            # 这个文件可能确实是按 basename 引用的，再按 --include 的默认约定
            # （放到 spacemit 顶层）试一次。
            pass
    try:
        return _discover_once(kernel, preprocessor, dtc, board, explicit, False, False)
    except ToolError as error:
        die(str(error))


def classify_local_files(dependencies, preprocessed, staging, local_map, board, symlink_dirs):
    """按文件在临时树里的位置区分内核文件和本地文件。

    依赖路径是 gcc/dtc 记录的临时树路径，不解析符号链接，这样“放在 spacemit/
    顶层”和“保留子目录”两种映射都能按用户写的名字判断。符号链接子目录里的文件
    无法写进补丁层（统一 diff 不能可靠地新建目录链接），一旦板子真的用到就明确拒绝。
    """
    preprocessed_real = preprocessed.resolve()
    spacemit = staging / DTS_DIR
    targets = {}
    for norm in dependencies:
        try:
            is_preprocessed = norm.resolve() == preprocessed_real
        except (OSError, RuntimeError):
            is_preprocessed = False
        if norm == preprocessed or is_preprocessed:
            continue
        try:
            rel = norm.relative_to(spacemit).as_posix()
        except ValueError:
            if _under(norm, staging):
                continue  # include-prefixes 或 include/dt-bindings 里的内核文件
            die(f'板级设备树编译时用到了 {norm}，它不在本次生成的内核设备树目录里。'
                f'这通常是因为 .dts 或它引用的文件里用了绝对路径、或越出 spacemit/ 的 #include。'
                f'请先把 #include 字符串改成相对路径（文件放到板级 .dts 旁边，子目录会保留）。'
                f'只加 --include 不会改写 #include 字符串，不能解决这个问题。')
        if rel == board.name:
            continue
        for prefix in symlink_dirs:
            if rel == prefix or rel.startswith(prefix + '/'):
                die(f'板级目录里的符号链接子目录 {board.parent / prefix} 指向别处，'
                    f'它里面的 {rel} 不会被写进补丁层（补丁不能可靠地新建目录链接）。'
                    f'请把这些文件复制到板级目录里（改成普通子目录），'
                    f'或用 --include 逐个给出。')
        entry = local_map.get(rel)
        if entry is None:
            continue  # 内核自带文件
        source, target_rel, real = entry
        check_target_path(target_rel, source)
        if target_rel in targets and targets[target_rel][1] != real:
            die(f'两个不同的本地文件都要放到 {DTS_DIR}/{target_rel}：'
                f'{targets[target_rel][0]} 和 {source}。请调整文件名或 #include 路径。')
        targets[target_rel] = (source, real)
    return targets


def read_local_content(path, source):
    """读取要放进补丁层的本地文件，并拒绝目录和空文件。"""
    if not path.is_file():
        die(f'本地文件 {source} 不是普通文件，无法放进补丁层。'
            f'请把它改成普通文件，或去掉对它的 #include。')
    content = read_bytes_checked(
        path, '本地文件', '请检查这个文件的权限，或把它改成当前用户可读的文件。')
    if not content:
        die(f'本地文件 {source} 是空文件。GNU patch/quilt 不能用统一 diff 新建空文件；'
            f'请在文件里加一行注释（例如 // 保留）后重试，或去掉对它的 #include。')
    return content


def _check_kernel_target(kernel, rel, source):
    """目标路径或它的父路径与内核里已有的路径冲突时，给出中文错误。"""
    current = kernel.spacemit
    for part in PurePosixPath(rel).parent.parts:
        if part in ('', '.'):
            continue
        current = current / part
        if os.path.lexists(current) and (current.is_symlink() or not current.is_dir()):
            die(_conflict_message(rel, source, 'parent'))
    existing = kernel.spacemit / rel
    if not os.path.lexists(existing):
        return None
    if existing.is_symlink() or not existing.is_file():
        die(_conflict_message(rel, source, 'target-dir'))
    return existing


def finalize_local_files(targets, kernel):
    """目标路径已经在内核里时：内容相同就用内核那份，其余情况都要求改名。"""
    kept = {}
    for rel in sorted(targets):
        source, real = targets[rel]
        content = read_local_content(real, source)
        existing = _check_kernel_target(kernel, rel, source)
        if existing is not None:
            if read_bytes_checked(existing, '内核源码里的文件',
                                 '请检查内核源码目录的权限，或重新准备内核源码目录。') == content:
                # 常见情况：把参考板 .dts 原样复制到了自己目录里，直接使用内核那份。
                continue
            die(f'本地文件 {source} 要放到 {DTS_DIR}/{rel}，但内核源码里已有同名文件且内容不同。'
                f'请给本地文件改名，并把引用它的 #include 一起改掉。')
        kept[rel] = (source, content)
    return kept


def extra_include_files(include_files, board, targets, kernel):
    """--include 里没有被引用到的文件，按约定放到设备树目录顶层。"""
    used = {real for _, real in targets.values()}
    extras = {}
    for path in include_files:
        real = path.resolve()
        if real == board or real in used or kernel.is_kernel_file(real):
            continue
        name = path.name
        if name == board.name:
            die(f'两个不同的本地文件都要放到 {DTS_DIR}/{name}：{board} 和 {path}。'
                f'请给其中一个改名，并同步修改引用它的 #include。')
        check_component(name, f'--include 文件 {path} 的目标文件名')
        content = read_local_content(real, path)
        existing = _check_kernel_target(kernel, name, path)
        if existing is not None:
            if read_bytes_checked(existing, '内核源码里的文件',
                                 '请检查内核源码目录的权限，或重新准备内核源码目录。') == content:
                continue
            die(f'--include 给出的 {path} 要放到 {DTS_DIR}/{name}，'
                f'但内核源码里已有同名文件且内容不同。请给它改名后重试。')
        if name in targets or (name in extras and extras[name][2] != real):
            die(f'两个不同的本地文件都要放到 {DTS_DIR}/{name}。请调整文件名。')
        extras[name] = (path, content, real)
    return extras


def staged_build(kernel, preprocessor, dtc, board, board_content, local_files):
    """把补丁层会放进内核源码树的文件摆好，按内核构建的原始参数再编译一次。

    这一次不允许额外的包含目录（-i/-iquote）：只要它能编过，生成的源码补丁在内核里就能编过。
    任何依赖跑到临时树外面（例如绝对路径 #include）都会在这里被拦下。
    """
    work = _workdir('staged')
    staging = work / 'tree'
    spacemit = _staging_tree(kernel, staging)

    try:
        staged_board = spacemit / board.name
        staged_board.write_bytes(board_content)
        for rel, (_, content) in local_files.items():
            destination = spacemit / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
    except OSError as error:
        die(f'无法在临时源码树里写入补丁层文件：{error}。'
            f'这是工具自身的路径问题，不是 gcc/dtc 故障；'
            f'请确认临时目录可写，并把完整错误反馈给维护者。')

    include_prefixes = staging / 'scripts/dtc/include-prefixes'
    cpp_dep = work / 'cpp.dep'
    preprocessed = work / 'board.dts.tmp'
    _run_preprocessor(
        preprocessor, staged_board, include_prefixes, cpp_dep, preprocessed,
        f'生成的补丁层无法预处理 {board.name}',
        '按上面的错误修改设备树或它引用的文件后重试；当前输入生成的内核会编译不过。')

    dtc_dep = work / 'dtc.dep'
    dtb = work / 'board.dtb'
    _run_dtc(
        dtc, preprocessed, dtb, [spacemit, include_prefixes], dtc_dep,
        f'生成的补丁层无法编译 {board.name}',
        '按上面的错误修改设备树或它引用的文件后重试；当前输入生成的内核会编译不过。')

    root = staging.resolve()
    preprocessed_real = preprocessed.resolve()
    for path in _dependency_paths(cpp_dep) + _dependency_paths(dtc_dep):
        try:
            real = path.resolve()
        except (OSError, RuntimeError) as error:
            die(f'无法解析设备树依赖 {path} 的路径：{error}。'
                f'请检查 .dts 引用里的符号链接，改成普通文件后重试。')
        if real == preprocessed_real:
            continue
        try:
            real.relative_to(root)
        except ValueError:
            die(f'生成的补丁层编译时会用到 {path}，它不在补丁层会放进内核的文件里。'
                f'这通常是因为 .dts 或它引用的文件里用了绝对路径、或越出 spacemit/ 的 #include。'
                f'请先把 #include 字符串改成相对路径（文件放到板级 .dts 旁边，子目录会保留）。'
                f'--include 只负责把文件复制进补丁层，不会改写 #include 字符串。')
    return dtb


# ---------------------------------------------------------------------------
# 从编出的 .dtb（扁平设备树，FDT）里读根节点的 model 和 compatible。
# 不再从 DTS 文本里猜：宏、条件编译和 BOM 都由 cpp/dtc 处理完了。
# ---------------------------------------------------------------------------
FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9


def read_fdt_root_props(path):
    data = read_bytes_checked(
        path, '设备树文件',
        '请确认临时目录可写、磁盘空间充足，并把完整错误反馈给维护者。')
    if len(data) < 40:
        die(f'{path} 不是有效的设备树文件（长度不足）。')
    try:
        (magic, total, off_struct, off_strings, _, _, _, _, size_strings,
         size_struct) = struct.unpack_from('>10I', data, 0)
    except struct.error:
        die(f'{path} 不是有效的设备树文件（头部不完整）。')
    if (magic != FDT_MAGIC or total < 40 or total > len(data)
            or off_struct + size_struct > total
            or off_strings + size_strings > total):
        die(f'{path} 不是有效的设备树文件（头部字段不一致）。')

    props = {}
    position = off_struct
    end = off_struct + size_struct
    depth = 0

    def align(value):
        return off_struct + ((value - off_struct + 3) & ~3)

    try:
        while position + 4 <= end:
            tag = struct.unpack_from('>I', data, position)[0]
            position += 4
            if tag == FDT_BEGIN_NODE:
                stop = data.index(b'\0', position, end)
                position = align(stop + 1)
                depth += 1
            elif tag == FDT_END_NODE:
                depth -= 1
            elif tag == FDT_PROP:
                length, name_offset = struct.unpack_from('>II', data, position)
                position += 8
                if position + length > end:
                    raise ValueError('property length out of range')
                value = data[position:position + length]
                position = align(position + length)
                if depth == 1:
                    stop = data.index(b'\0', off_strings + name_offset,
                                      off_strings + size_strings)
                    name = data[off_strings + name_offset:stop].decode(
                        'utf-8', 'surrogateescape')
                    props[name] = value
            elif tag == FDT_NOP:
                continue
            elif tag == FDT_END:
                break
            else:
                raise ValueError(f'unknown tag {tag}')
    except (ValueError, struct.error) as error:
        die(f'{path} 不是有效的设备树文件：{error}。')

    model = None
    if 'model' in props:
        text = props['model'].split(b'\0', 1)[0].decode('utf-8', 'surrogateescape')
        model = text or None
    compatible = []
    if 'compatible' in props:
        # compatible 是若干以 NUL 结尾的字符串拼接而成。按位置解析，只去掉最后一个
        # 结尾 NUL 造成的空项；中间的（包括第一个）空字符串必须保留，否则后面会
        # 拿错值去和 machdb 比较。
        items = props['compatible'].split(b'\0')
        if items and items[-1] == b'':
            items.pop()
        compatible = [item.decode('utf-8', 'surrogateescape') for item in items]
    return model, compatible


_BOARD_FACTS = {}


def kernel_board_facts(kernel, preprocessor, dtc):
    """编译内核 spacemit 目录里每个 .dts，取它们的 model 和第一个 compatible。"""
    key = str(kernel.root)
    if key in _BOARD_FACTS:
        return _BOARD_FACTS[key]
    facts = []
    for dts in sorted(kernel.spacemit.glob('*.dts')):
        # 临时目录名不要拼 dts.stem：内核里的文件名可能含逗号，GCC 的
        # -Wp,-MMD,<路径> 会被逗号拆开。
        work = _workdir('kernel-board')
        cpp_dep = work / 'cpp.dep'
        preprocessed = work / 'board.dts.tmp'
        _run_preprocessor(
            preprocessor, dts, kernel.include_prefixes, cpp_dep, preprocessed,
            f'无法预处理内核自带的板级设备树 {dts.name}',
            '无法核对新板的 model 和 compatible 是否与内核里的板子重复；'
            '请确认 gcc（或 cpp）和 device-tree-compiler 工作正常。')
        dtc_dep = work / 'dtc.dep'
        dtb = work / 'board.dtb'
        _run_dtc(
            dtc, preprocessed, dtb,
            [kernel.spacemit, kernel.include_prefixes], dtc_dep,
            f'无法编译内核自带的板级设备树 {dts.name}',
            '无法核对新板的 model 和 compatible 是否与内核里的板子重复；'
            '请确认 gcc（或 cpp）和 device-tree-compiler 工作正常。')
        model, compatible = read_fdt_root_props(dtb)
        facts.append((dts.name, model, compatible[0] if compatible else None))
    _BOARD_FACTS[key] = facts
    return facts


# ---------------------------------------------------------------------------
# 取得原始源码包（缓存或下载）
# ---------------------------------------------------------------------------
def cache_root():
    if os.environ.get('PACKAGING_SOURCE_CACHE'):
        return Path(os.environ['PACKAGING_SOURCE_CACHE'])
    base = os.environ.get('XDG_CACHE_HOME') or (
        os.path.join(os.environ['HOME'], '.cache') if os.environ.get('HOME') else None)
    if not base:
        die('无法确定源码缓存目录：HOME 未设置。请设置 HOME，或用 PACKAGING_SOURCE_CACHE 指定目录。')
    return Path(base) / 'debian-packaging-sources'


# 同一次运行里会多次读同一个源码包；不缓存的话每次都要重新校验几百 MiB 的摘要。
_ORIG_TARBALLS = {}


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def load_sources(soc):
    """读取并校验 sources.json。

    可以直接编辑这个文件（例如把 orig_tarball.url 指向本机源码包），所以
    读取失败、JSON 语法错误和字段缺失都必须给出中文说明和下一步，不能把
    KeyError/JSONDecodeError/AttributeError 抛给用户。校验规则与
    packaging/build-package.sh 一致，包括 sha256 先转小写再比较。
    """
    path = PACKAGING / 'linux' / soc / 'sources.json'
    try:
        body = path.read_bytes()
    except FileNotFoundError:
        die(f'找不到 {path}。请确认 packaging/linux/{soc}/ 目录来自完整的仓库；'
            f'如果打包目录不全，请重新获取 debian-builder。')
    except OSError as error:
        die(f'无法读取 {path}：{_error_text(error)}。请检查文件权限后重试。')
    try:
        text = body.decode('utf-8')
    except UnicodeDecodeError as error:
        die(f'{path} 不是 UTF-8 编码的文本：{error}。请用 UTF-8 重新保存这个文件。')
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        die(f'{path} 不是有效的 JSON：第 {error.lineno} 行第 {error.colno} 列：{error.msg}。'
            f'请按 packaging/linux/{soc}/sources.json 的格式修正这个文件。')
    if not isinstance(data, dict):
        die(f'{path} 的顶层必须是一个 JSON 对象。'
            f'请按 packaging/linux/{soc}/sources.json 的格式修正这个文件。')

    def required(key):
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            die(f'{path} 的字段 {key} 必须是非空字符串。'
                f'请按 packaging/linux/{soc}/sources.json 的格式修正这个文件。')
        return value.strip()

    sources = dict(data)
    for key in ('source', 'upstream_version', 'debian_revision', 'commit'):
        sources[key] = required(key)

    orig = data.get('orig_tarball')
    if orig is not None:
        if not isinstance(orig, dict):
            die(f'{path} 的字段 orig_tarball 必须是一个对象，包含 url、sha256 和 commit。'
                f'请按 packaging/linux/{soc}/sources.json 的格式修正这个文件。')
        missing = [key for key in ('url', 'sha256', 'commit')
                   if not isinstance(orig.get(key), str) or not orig[key].strip()]
        if missing:
            die(f'{path} 的 orig_tarball 缺少 {"、".join(missing)}。'
                f'请补全 url、sha256 和 commit，或者删掉 orig_tarball 并改用 --source-tree。')
        url = orig['url'].strip()
        sha256 = orig['sha256'].strip().lower()
        commit = orig['commit'].strip().lower()
        if any(char.isspace() for char in url):
            die(f'{path} 的 orig_tarball.url 不能包含空白。'
                f'请填写 http(s):// 下载地址、file:// 地址或本机文件路径。')
        if not re.fullmatch(r'[0-9a-f]{64}', sha256):
            die(f'{path} 的 orig_tarball.sha256 不是 64 位十六进制摘要：「{orig["sha256"]}」。'
                f'请填写 sha256sum 输出的小写十六进制值。')
        if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', commit):
            die(f'{path} 的 orig_tarball.commit 必须是完整的 40 位或 64 位十六进制提交号。'
                f'请填写这个源码包对应的完整提交。')
        sources['orig_tarball'] = {'url': url, 'sha256': sha256, 'commit': commit}
    else:
        sources['orig_tarball'] = None
    return sources


def orig_tarball(sources, *, offline=False):
    orig = sources.get('orig_tarball')
    if not isinstance(orig, dict) or not orig:
        die('sources.json 没有 orig_tarball。请用 --source-tree 指定已准备好的内核源码目录'
            '（packaging/build-package.sh linux <芯片> --prepare-only 打印的“源码目录”）。')
    # 直接调用本函数的地方（测试或脚本内部）也应该允许大写摘要，先规范成小写。
    sha256 = str(orig.get('sha256', '')).strip().lower()
    if not re.fullmatch(r'[0-9a-f]{64}', sha256):
        die('sources.json 的 orig_tarball.sha256 必须是 64 位十六进制摘要。'
            '请填写原始源码包的 SHA256（sha256sum 输出的小写十六进制值）。')
    if str(orig.get('commit', '')).lower() != sources['commit'].lower():
        die('sources.json 里 orig_tarball 对应的提交与 commit 不同，原始源码包已不对应这棵树。'
            '请更新 orig_tarball.commit，或用 --source-tree 指定已准备好的内核源码目录。')
    url = str(orig.get('url', '')).strip()
    name = url.rsplit('/', 1)[-1]
    if not name:
        die('sources.json 的 orig_tarball.url 是空的，无法确定原始源码包文件名。'
            '请填写 http(s):// 下载地址、file:// 地址或本机文件路径。')
    key = (url, sha256)
    if key in _ORIG_TARBALLS:
        return _ORIG_TARBALLS[key]
    directory = cache_root() / 'orig'
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        die(f'无法创建源码缓存目录 {directory}：{_error_text(error)}。'
            f'请用 PACKAGING_SOURCE_CACHE 指定一个可写的目录，'
            f'或检查该路径是否存在同名文件。')
    path = directory / name
    try:
        cached_ok = path.is_file() and sha256_file(path) == sha256
    except OSError as error:
        info(f'提示: 无法读取缓存里的 {path}（{_error_text(error)}），将重新获取。')
        cached_ok = False
    if cached_ok:
        _ORIG_TARBALLS[key] = path
        return path
    partial = path.with_name(path.name + '.partial')
    # 与 packaging/build-package.sh 的处理保持一致：http(s) 才用 curl 下载；
    # file:// 去掉前缀后复制；其余写法当成本机路径直接复制。
    if url.startswith(('http://', 'https://')):
        if offline:
            die(f'缺少源码包或摘要不符 / Missing or invalid offline source: {path}. Expected SHA256 {sha256}.')
        info(f'下载原始源码包 {url}（三四百 MiB，build-kernel.sh 之后会复用）')
        try:
            subprocess.run(['curl', '-fL', '--retry', '5', '--connect-timeout', '30',
                            '-o', str(partial), url], check=True)
        except FileNotFoundError:
            try:
                with urllib.request.urlopen(url, timeout=60) as response, \
                        open(partial, 'wb') as output:
                    shutil.copyfileobj(response, output, 1 << 20)
            except OSError as error:
                die(f'下载 {url} 失败：{_error_text(error)}。'
                    f'请检查网络，或用 --source-tree 指定内核源码目录。')
        except (subprocess.CalledProcessError, OSError) as error:
            reason = (f'：{_error_text(error)}' if isinstance(error, OSError) else '')
            die(f'下载 {url} 失败{reason}。'
                f'请检查网络，或用 --source-tree 指定内核源码目录。')
    else:
        local = url[len('file://'):] if url.startswith('file://') else url
        info(f'使用本机原始源码包 {local}')
        try:
            shutil.copyfile(local, partial)
        except OSError as error:
            die(f'无法读取原始源码包 {local}：{_error_text(error)}。'
                f'请检查 sources.json 的 orig_tarball.url：本机路径要写成当前用户可读的文件，'
                f'或改用 --source-tree 指定内核源码目录。')
    try:
        actual = sha256_file(partial)
    except OSError as error:
        die(f'无法读取刚取得的原始源码包 {partial}：{_error_text(error)}。'
            f'请检查源码缓存目录 {directory} 的权限和磁盘空间。')
    if actual != sha256:
        try:
            partial.unlink()
        except OSError:
            pass
        die(f'原始源码包 {url} 的摘要与 sources.json 记录的 sha256 不符'
            f'（应为 {sha256}，实际 {actual}）。请检查文件后重试。')
    try:
        partial.rename(path)
    except OSError as error:
        die(f'无法把原始源码包写入源码缓存 {path}：{_error_text(error)}。'
            f'请检查源码缓存目录 {directory} 的权限和磁盘空间。')
    _ORIG_TARBALLS[key] = path
    return path


# ---------------------------------------------------------------------------
# 生成补丁：按字节处理，统一 diff 用 surrogateescape 解码，写回时字节不变。
# ---------------------------------------------------------------------------
def _split_lines(text):
    """只按换行符分行，保留每行原来的结尾（包括 \\r\\n），与补丁的字节语义一致。"""
    if text == '':
        return []
    parts = text.split('\n')
    lines = [part + '\n' for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def unified(old, new, rel):
    if old == new:
        die(f'{rel} 没有变化。')
    old_text, new_text = decode(old), decode(new)
    diff = list(difflib.unified_diff(
        _split_lines(old_text), _split_lines(new_text), 'a/' + rel, 'b/' + rel, n=3))
    if not diff:
        die(f'{rel} 没有变化。')
    output = []
    for line in diff:
        if line.endswith('\n'):
            output.append(line)
        else:
            # 文件最后一行没有换行；补丁里要用标准标记说明，否则会悄悄多出一个换行。
            output.append(line + '\n')
            output.append('\\ No newline at end of file\n')
    return encode(''.join(output))


def new_file(body, rel):
    lines = _split_lines(decode(body))
    if not lines:
        die(f'不能把空文件放进补丁层：{rel}。请给文件加一行注释，或去掉对它的 #include。')
    header = f'--- /dev/null\n+++ b/{rel}\n@@ -0,0 +1,{len(lines)} @@\n'
    output = [encode(header)]
    for line in lines:
        if line.endswith('\n'):
            output.append(encode('+' + line))
        else:
            output.append(encode('+' + line + '\n\\ No newline at end of file\n'))
    return b''.join(output)


def add_dtb_to_makefile(makefile, soc, dtb):
    # 新板子沿用参考板那一行（或续行块）的配置符号，例如 CONFIG_SOC_SPACEMIT_K3。
    reference = SOC[soc]['reference_dtb']
    symbol = None
    joined = makefile.replace('\\\n', ' ')
    for line in joined.splitlines():
        match = re.match(r'dtb-\$\((CONFIG_[A-Z0-9_]+)\)\s*\+=(.*)', line)
        if match and reference in match.group(2).split():
            symbol = match.group(1)
    if not symbol:
        die(f'在设备树 Makefile 里找不到参考板 {reference}，无法确定芯片的配置符号。')
    if re.search(r'(^|\s)' + re.escape(dtb) + r'(\s|$)', joined, re.M):
        die(f'Makefile 里已经有 {dtb}，请换一个板名。')
    entry = f'dtb-$({symbol}) += {dtb}\n'
    lines = makefile.splitlines(keepends=True)
    # 放在 obj-$(CONFIG_BUILTIN_DTB) 之前，其余情况放在文件末尾。
    for index, line in enumerate(lines):
        if line.startswith('obj-$(CONFIG_BUILTIN_DTB)'):
            return ''.join(lines[:index] + [entry] + lines[index:])
    return makefile + entry


def stubble_model_matches(firmware_model, machdb_model):
    """按 stubble pe.c 的规则判断固件 model 是否会命中这条 machdb 的 Model 行。

    pe.c 跳过行首和 "Model:" 后的空白，行尾的空格和制表符保留在行内容里；
    固件 model 与行内容逐字节比较，要么等长，要么行内容的下一个字节是空白。
    """
    entry = machdb_model
    if not entry.startswith(firmware_model):
        return False
    return len(entry) == len(firmware_model) or entry[len(firmware_model)] in ' \t'


FIRMWARE_MODEL_HINT = ('请查固件设备树源码或进入 Linux 前的串口日志。'
                       '/proc/device-tree/model 可能已是 stubble 选中的内核设备树板名。'
                       ' Check the firmware sources or serial log before Linux starts. '
                       '/proc/device-tree/model may show the tree selected by stubble.')


def check_firmware_model(model, explicit, board_name='板子'):
    """拒绝 stubble 的 machdb 解析无法表示的 model。

    pe.c 在 "Model:" 之后跳过空格和制表符，所以开头的空白写进 machdb 后会被
    跳过，固件字符串永远匹配不上。行尾的空格和制表符会原样留在行内容里，
    可以精确匹配，因此只拒绝开头的空白。
    """
    source = '--firmware-model' if explicit else f'编出的 {board_name}.dtb 的 model'
    if '\n' in model or '\r' in model:
        fix = '请传固件实际报告的字符串' if explicit else '请改掉 .dts 里 model 的换行'
        die(f'{source} 含换行，machdb 的 Model 行无法表示。{fix}。{FIRMWARE_MODEL_HINT}')
    if not model.strip():
        if explicit:
            die('--firmware-model 不能为空。' + FIRMWARE_MODEL_HINT)
        die(f'{source} 是空的或只有空白。请在本板 .dts 的根节点写上固件实际报告的 model，'
            f'或用 --firmware-model 指定固件报告的字符串。{FIRMWARE_MODEL_HINT}')
    if model != model.lstrip(' \t'):
        fix = (FIRMWARE_MODEL_HINT if explicit
               else '请去掉 .dts 里 model 开头的空格')
        die(f'{source} "{model}" 以空格或制表符开头。'
            f'stubble 读取 machdb 的 Model 行时会先跳过这段空白，这个值永远匹配不上。{fix}')


def edit_boards(text, soc, flavour, board):
    match = re.search(r"^(\s*)'" + re.escape(flavour) + r"': \(([^)]*)\),\s*$", text, re.M)
    if not match:
        die(f'stubble-image.py 里找不到 {flavour} 的板型列表，打包目录结构可能变了。')
    names = re.findall(r"'([^']+)'", match.group(2))
    if board in names:
        die(f'stubble-image.py 已经包含 {board}。')
    # K1 的内核镜像只封装一份设备树（启动时无条件使用），所以替换；K3 按固件 model 自动选择，所以追加。
    names = [board] if soc == 'k1' else names + [board]
    body = ', '.join(f"'{name}'" for name in names) + (',' if len(names) == 1 else '')
    return text[:match.start()] + f"{match.group(1)}'{flavour}': ({body})," + text[match.end():]


def read_machdb(data):
    """列出登记的板名及每个 compatible 对应的原文，供生成补丁和查看内核包共用。"""
    models, pending, by_compatible = [], [], {}
    # stubble 的 pe.c 按换行或回车分行。Model 行末空白参与匹配。
    for raw in re.split(r'[\r\n]', decode(data).partition('\0')[0]):
        line = raw.lstrip(' \t')
        if line.startswith('Model:'):
            model = line[len('Model:'):].lstrip(' \t')
            if model:
                models.append(model)
                pending.append(model)
        elif line.startswith('Compatible:'):
            value = line[len('Compatible:'):].strip(' \t')
            if value:
                by_compatible.setdefault(value, []).extend(pending)
            pending.clear()
    return models, by_compatible


def check_k3(kernel, preprocessor, dtc, pkg, board_name, compatible, firmware_models):
    """用编出的 .dtb 里的真实值核对 K3 的 model 和 compatible。"""
    if not compatible:
        die(f'编出的 {board_name}.dtb 根节点没有 compatible。'
            f'请在本板 .dts 的根节点写上自己的 compatible，例如 '
            f'compatible = "acme,k3-box", "spacemit,k3";。')
    # machdb.txt 按行保存 Model/Compatible。compatible 里的 LF 会让 Compatible
    # 行在这里被截断，CR 会被按行处理的工具当成另一行；两种情况都无法把完整的
    # compatible 写进 machdb，板子启动时永远选不到自己的设备树。
    if '\n' in compatible[0] or '\r' in compatible[0]:
        die(f'编出的 {board_name}.dtb 根节点第一个 compatible 含换行符（LF 或 CR）。'
            f'machdb.txt 逐行保存 Model 和 Compatible，换行会把 Compatible 截断，'
            f'stubble 永远匹配不到这份设备树。请把 .dts 里这个字符串写成一行，例如 '
            f'compatible = "acme,k3-box", "spacemit,k3";。')
    if not compatible[0].strip():
        die(f'编出的 {board_name}.dtb 根节点第一个 compatible 是空字符串。'
            f'K3 的 stubble 用这个值匹配 machdb.txt，空字符串永远匹配不上。'
            f'请删掉空的 compatible 项，把本板的 compatible 写在第一位，例如 '
            f'compatible = "acme,k3-box", "spacemit,k3";。')
    if compatible[0] != compatible[0].strip():
        die(f'编出的 {board_name}.dtb 根节点第一个 compatible "{compatible[0]}" 首尾有空白字符。'
            f'machdb.txt 的 Compatible 行会去掉首尾空白，无法与这个值匹配。'
            f'请去掉 .dts 里这个字符串首尾的空格或制表符，写成 '
            f'compatible = "acme,k3-box", "spacemit,k3";。')
    primary = compatible[0]
    facts = kernel_board_facts(kernel, preprocessor, dtc)

    for name, _, kernel_compatible in facts:
        if kernel_compatible and kernel_compatible == primary:
            die(f'根节点第一个 compatible 是 {primary}，与内核里的板子 {name} 相同。'
                f'K3 的 stubble 默认按封装顺序检查每份设备树的首个 compatible 和固件 model 映射，'
                f'重复的 compatible 会让本板选到别的 .dtb。'
                f'请在本板 .dts 的根节点定义自己的 compatible，例如 "acme,k3-box"。')

    for firmware_model in firmware_models:
        for name, kernel_model, _ in facts:
            if kernel_model and kernel_model == firmware_model:
                die(f'固件 model "{firmware_model}" 与内核里的板子 {name} 的设备树 model 相同。'
                    f'两块板用同一个 model 无法区分。请给本板根节点一个自己的 model'
                    f'，或用 --firmware-model 给出固件实际报告的字符串。{FIRMWARE_MODEL_HINT}')

    machdb_path = pkg / 'debian' / 'lib' / 'stubble' / 'machdb.txt'
    existing_models, known_compatible = read_machdb(read_bytes_checked(
        machdb_path, '打包目录里的 machdb.txt',
        '请确认 packaging/linux/<芯片>/debian/lib/stubble/ 来自完整的仓库。'))

    if primary in known_compatible:
        die(f'根节点第一个 compatible 是 {primary}，已经在 machdb.txt 里登记。'
            f'K3 的 stubble 默认按封装顺序检查每份设备树的首个 compatible 和固件 model 映射，'
            f'重复的 compatible 会让本板选到别的 .dtb。'
            f'请在本板 .dts 的根节点定义自己的 compatible，例如 "acme,k3-box"。')

    for firmware_model in firmware_models:
        for entry in existing_models:
            if stubble_model_matches(firmware_model, entry):
                die(f'machdb.txt 里已经有 Model: {entry}，与固件 model "{firmware_model}" 冲突。'
                    f'stubble 从上往下取第一个匹配的 model，所以固件 model 必须在 machdb.txt 里唯一，'
                    f'否则两块板会选到同一份设备树。请给本板一个与固件一致、又不与现有板子重复的 model。'
                    f'如果本板沿用 SpacemiT 原厂固件，需要先改 U-Boot 或 EDK2 设备树里的 model。')


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
class BoardArgumentParser(argparse.ArgumentParser):
    """Keep the original argparse error alongside its Chinese translation."""

    def error(self, message):
        translated = self._translate(message)
        if translated != message:
            sys.stderr.write(f'错误: {translated}\n')
        sys.stderr.write(f'Error: {message}\n'
                         '查看用法 / See packaging/new-board-layer.py --help\n')
        raise SystemExit(2)

    def _translate(self, message):
        match = re.search(r'the following arguments are required: (.*)', message)
        if match:
            names = match.group(1).replace(' and ', ', ').split(', ')
            return '缺少必需参数 ' + '、'.join(name.strip() for name in names) + '。'
        match = re.search(r"argument (--[^:]+): invalid choice: (.*?) "
                          r"\(choose from (.*)\)", message)
        if match:
            return (f'{match.group(1)} 的值 {match.group(2)} 不合法，'
                    f'只能从 {match.group(3)} 里选。')
        match = re.search(r'unrecognized arguments: (.*)', message)
        if match:
            return f'无法识别的参数：{match.group(1)}。'
        match = re.search(r'argument (--[^:]+): expected one argument', message)
        if match:
            return f'{match.group(1)} 后面缺少值。'
        match = re.search(r'ambiguous option: (.*?) could match (.*)', message)
        if match:
            return f'{match.group(1)} 有歧义，可能是 {match.group(2)}。'
        return '命令行参数不正确。'


def main():
    # 输出里可能有无法解码的 model、compatible 或路径，打印时转义而不是抛异常。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='backslashreplace')
    parser = BoardArgumentParser(
        add_help=False,
        description='为自己的 K3 或 K1 板生成内核补丁。\nGenerate kernel patches for a custom K3 or K1 board.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='Acme 是虚构的示例厂商。请换成自己的文件和维护人信息。\n'
               'Acme is a fictional manufacturer. Substitute your file and maintainer details.\n'
               '  packaging/new-board-layer.py --soc k3 --bsp-tag k3-br-v1.0.11 --dts ~/acme/k3-acme-box.dts \\\n'
               '      --maintainer "Zhang San <zhangsan@acme.example>" --output acme-layer\n'
               '  ./builder kernel k3 --bsp-tag k3-br-v1.0.11 --layer acme-layer --dry-run\n')
    parser.add_argument('-h', '--help', action='help', help='查看用法 / show this help')
    parser.add_argument('--soc', required=True, choices=sorted(SOC), help='芯片 / target platform')
    parser.add_argument('--dts', required=True, metavar='FILE',
                        help='板级设备树源文件，文件名去掉 .dts 即板名 / board device tree. '
                             'The .dts file name without the extension names the board.')
    parser.add_argument('--include', action='append', default=[], metavar='FILE',
                        help='内核树之外的 .dtsi 或头文件，可重复 / extra .dtsi or header. Repeat per file.')
    parser.add_argument('--firmware-model', action='append', default=[], metavar='MODEL',
                        help='K3 固件报告的板名，默认取设备树 model，可重复 / '
                             'K3 model reported before Linux starts. Repeat for each name. '
                             'Defaults to the new tree’s model.')
    parser.add_argument('--config', metavar='FILE', help='内核配置片段 / kernel config fragment')
    parser.add_argument('--maintainer', required=True, metavar='CONTACT',
                        help='维护人 / maintainer, "Name <email>"')
    parser.add_argument('--suffix', metavar='SUFFIX',
                        help='版本后缀 / version suffix, + followed by letters, digits or dots (default +<board>1)')
    parser.add_argument('--output', required=True, metavar='DIR', help='输出目录 / new or empty layer directory')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--source-tree', metavar='DIR',
                        help='准备好的内核源码目录 / prepared kernel tree. Default source is the archive in sources.json.')
    source.add_argument('--bsp-tag', metavar='TAG', help='读取指定的内核标签 / use a supported GitHub Linux tag')
    parser.add_argument('--from-git', type=Path, metavar='DIR', help='含该标签的本地仓库 / local repo with that tag')
    parser.add_argument('--commit', metavar='SHA', help='基于标签的本地提交 / full commit based on the tag')
    parser.add_argument('--offline', action='store_true', help='只用本地源码 / use cached sources or local Git only')
    args = parser.parse_args()
    if args.offline:
        os.environ['GIT_ALLOW_PROTOCOL'] = ''  # no lazy fetch from a partial clone
    if (args.from_git or args.commit or args.bsp_tag == '') and not args.bsp_tag:
        parser.error('请用 --bsp-tag 指定内核标签。 Supply --bsp-tag with the Linux tag.')
    args.board, args.dry_run = args.soc, False

    soc = args.soc
    maintainer = args.maintainer.strip()
    # 维护人会原样写进 Debian changelog 和 layer.json，必须在写任何文件前确认是合法 UTF-8。
    try:
        maintainer.encode('utf-8')
    except UnicodeEncodeError:
        die('--maintainer 不是有效的 UTF-8 文本。它要原样写进 Debian changelog，'
            '请用 UTF-8 编码重新输入维护人姓名和邮箱。')
    # ---- 先检查命令行输入，避免下载几百 MiB 之后才发现参数写错 ----
    dts_path = Path(args.dts)
    if not dts_path.is_file():
        die(f'找不到 --dts 指定的文件 {args.dts}，或它不是普通文件。'
            f'请给出板级设备树源文件（.dts）的路径。 Check the --dts path.')
    # 一律用解析后的绝对路径：--dts 里的 .. 和符号链接会让“同目录”的判断失效。
    board = resolve_checked(
        dts_path, '--dts 指定的文件',
        '请检查路径里的符号链接是否成环，或改用实际文件的路径。')
    if board.suffix != '.dts':
        die(f'--dts 指定的 {args.dts} 解析后是 {board}，文件名不是 .dts。'
            f'文件名（去掉 .dts）就是板名，请把它保存成真正的 .dts 文件后重试。')
    board_name = board.stem
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.+-]*', board_name):
        die('板名（.dts 文件名）的首字符必须是字母或数字，其余字符只能是'
            '字母、数字和 _ . + -。请按这个规则给 .dts 文件改名，例如 acme-k3-box.dts。')
    check_component(board.name, '--dts 的文件名')
    dtb = board_name + '.dtb'
    slug = re.sub(r'[^a-z0-9]+', '-', board_name.lower()).strip('-')

    preprocessor, dtc = find_tools()

    if not args.output or posixpath.normpath(args.output) in ('.', '..'):
        die(f'--output 不能是空串、. 或 ..（给的是「{args.output}」）。'
            f'请给出一个新的子目录名，例如 my-layer。')
    out = Path(args.output)
    if out.is_symlink():
        die(f'--output {out} 是符号链接。请直接给出实际目录的路径（不要经过链接），'
            f'或换一个新的子目录名，例如 my-layer。')
    if out.exists() and not out.is_dir():
        die(f'{out} 已存在，而且不是目录。请选择其他目录。 Choose another --output.')
    if out.is_dir():
        try:
            nonempty = any(out.iterdir())
        except OSError as error:
            die(f'无法读取输出目录 {out}：{_error_text(error)}。'
                f'请检查目录权限，或换一个当前用户可写、可读的 --output 目录。')
        if nonempty:
            die(f'{out} 已存在且不为空。请保留已有文件，换一个目录。 Choose an empty --output directory.')

    config_path = Path(args.config) if args.config else None
    if config_path is not None and not config_path.is_file():
        die(f'找不到 --config 指定的文件 {args.config}。')

    include_files = []
    for item in args.include:
        path = Path(item)
        if not path.exists():
            die(f'找不到 --include 指定的文件 {item}。'
                f'请检查路径和文件名是否正确，或先创建这个文件。')
        if not path.is_file():
            die(f'--include 指定的 {item} 不是普通文件（是目录或特殊文件）。'
                f'请给出具体的 .dtsi 或头文件。')
        # 用规范化的绝对路径去掉 ..，同时保留 --include 挂到的文件名：补丁层里的
        # 目标名要和 .dts 里 #include 写的一致，不能换成符号链接解析后的名字。
        absolute = Path(os.path.abspath(path))
        if absolute != board and absolute not in include_files:
            check_component(absolute.name, f'--include 文件 {item} 的目标文件名')
            include_files.append(absolute)

    suffix = args.suffix or '+' + re.sub(r'[^a-z0-9]', '', board_name.lower()) + '1'
    if not re.fullmatch(r'\+[0-9A-Za-z.]+', suffix):
        die('--suffix 必须以 + 开头，后面只能有字母、数字和点，例如 +acme1。')
    if not re.fullmatch(r'[^<>\n]+ <[^<>@\s]+@[^<>\s]+>', maintainer):
        die('--maintainer 要写成 "Name <email>"。')

    pkg = PACKAGING / 'linux' / soc
    sources = load_sources(soc)

    board_bytes = read_bytes_checked(
        board, '--dts 指定的文件',
        '请检查这个文件的权限；它需要是当前用户可读的板级设备树源文件（.dts）。')
    if not board_bytes:
        die(f'{board} 是空文件。请写入完整的设备树源文件后重试。')

    # ---- 内核输入、发现依赖、正式编译 ----
    kernel = kernel_inputs(args, sources)
    if kernel.is_kernel_file(board):
        die(f'--dts 指定的 {board} 在内核源码树 {kernel.root} 里。'
            f'放在这里的文件会被当作内核自带文件，不会写进补丁层；'
            f'请把 .dts 和它引用的本地文件移到内核源码树外，再重新生成。')
    if os.path.lexists(kernel.spacemit / board.name):
        die(f'内核源码里已经有 {DTS_DIR}/{board.name}（可能是文件、目录或符号链接），'
            f'请换一个 .dts 文件名（板名）。')

    dependencies, preprocessed, staging, local_map, symlink_dirs = discovery_dependencies(
        kernel, preprocessor, dtc, board, include_files)
    targets = classify_local_files(
        dependencies, preprocessed, staging, local_map, board, symlink_dirs)
    local_files = finalize_local_files(targets, kernel)
    extras = extra_include_files(include_files, board, targets, kernel)

    staged_dtb = staged_build(kernel, preprocessor, dtc, board, board_bytes, local_files)
    staged_model, staged_compatible = read_fdt_root_props(staged_dtb)

    if soc == 'k3':
        if args.firmware_model:
            models = []
            for model in args.firmware_model:
                check_firmware_model(model, explicit=True)
                models.append(model)
        elif staged_model:
            check_firmware_model(staged_model, explicit=False, board_name=board_name)
            models = [staged_model]
        else:
            die(f'编出的 {board_name}.dtb 根节点没有 model。'
                f'请在本板 .dts 的根节点写上固件实际报告的 model，'
                f'或用 --firmware-model 给出固件报告的字符串。{FIRMWARE_MODEL_HINT}')
        check_k3(kernel, preprocessor, dtc, pkg, board_name, staged_compatible, models)
        if staged_compatible[0].startswith('spacemit,'):
            print(f'提示: 根节点第一个 compatible 是 {staged_compatible[0]}。'
                  f'如果它与 SpacemiT 参考板相同，K3 会无法区分两块板。'
                  f'建议改成你们公司的前缀，例如 "acme,{soc}-box"。', file=sys.stderr)
    else:
        # K1 的内核镜像只封装一份设备树，启动时无条件使用，model 不参与选择。
        models = []
        if args.firmware_model:
            print('提示: K1 内核镜像只封装一份设备树，启动时直接使用，不按 model 选择；'
                  '--firmware-model 被忽略。', file=sys.stderr)

    # ---- 源码补丁 ----
    makefile_rel = f'{DTS_DIR}/Makefile'
    makefile_bytes = kernel.read_bytes(makefile_rel)
    makefile = decode(makefile_bytes)
    new_makefile = add_dtb_to_makefile(makefile, soc, dtb)
    source_patch = [
        encode(f'Description: Add the {board_name} device tree\n'
               f' Generated by debian-builder packaging/new-board-layer.py.\n'
               f'Author: {maintainer}\n'
               'Forwarded: not-needed\n'
               '---\n'),
        unified(makefile_bytes, encode(new_makefile), makefile_rel),
        new_file(board_bytes, f'{DTS_DIR}/{board.name}'),
    ]
    for rel in sorted(local_files):
        source_patch.append(new_file(local_files[rel][1], f'{DTS_DIR}/{rel}'))
    for name in sorted(extras):
        source_patch.append(new_file(extras[name][1], f'{DTS_DIR}/{name}'))

    # ---- 打包补丁 ----
    packaging_patch = [
        encode(f'Description: Seal the {board_name} device tree into the '
               f'{SOC[soc]["flavour"]} kernel image\n'
               f' Generated by debian-builder packaging/new-board-layer.py.\n'
               f'Author: {maintainer}\n'
               '---\n'),
    ]
    stubble_rel = 'debian/bin/stubble-image.py'
    stubble_bytes = read_bytes_checked(
        pkg / stubble_rel, '打包目录里的文件',
        f'请确认 packaging/linux/{soc}/ 来自完整的仓库，并检查文件权限。')
    stubble = decode(stubble_bytes)
    packaging_patch.append(unified(
        stubble_bytes, encode(edit_boards(stubble, soc, SOC[soc]['flavour'], board_name)),
        stubble_rel))

    if soc == 'k3':
        machdb_rel = 'debian/lib/stubble/machdb.txt'
        machdb_bytes = read_bytes_checked(
            pkg / machdb_rel, '打包目录里的文件',
            f'请确认 packaging/linux/{soc}/ 来自完整的仓库，并检查文件权限。')
        block = '\n'.join(f'Model: {model}\nCompatible: {staged_compatible[0]}\n'
                          for model in models)
        new_machdb_bytes = (machdb_bytes.rstrip(b'\n')
                            + encode(f'\n\n# --- {board_name}（new-board-layer.py 生成）---\n')
                            + encode(block))
        packaging_patch.append(unified(machdb_bytes, new_machdb_bytes, machdb_rel))
        # stubble-image.py 构建时核对 SOURCE.json 里每个文件的 SHA256，machdb.txt 变了要同步。
        source_rel = 'debian/lib/stubble/SOURCE.json'
        source_bytes = read_bytes_checked(
            pkg / source_rel, '打包目录里的文件',
            f'请确认 packaging/linux/{soc}/ 来自完整的仓库，并检查文件权限。')
        old_hash = hashlib.sha256(machdb_bytes).hexdigest()
        new_hash = hashlib.sha256(new_machdb_bytes).hexdigest()
        if f'"machdb.txt": "{old_hash}"' not in decode(source_bytes):
            die('SOURCE.json 里 machdb.txt 的摘要与打包目录里的文件不一致，打包目录可能被改过。')
        source_text = decode(source_bytes)
        packaging_patch.append(unified(
            source_bytes, encode(source_text.replace(old_hash, new_hash)), source_rel))

    if config_path is not None:
        fragment_rel = SOC[soc]['config_fragment']
        fragment_bytes = read_bytes_checked(
            pkg / fragment_rel, '打包目录里的内核配置片段',
            f'请确认 packaging/linux/{soc}/ 来自完整的仓库，并检查文件权限。')
        extra_bytes = read_bytes_checked(
            config_path, '--config 指定的文件',
            '请检查这个文件的权限；它需要是当前用户可读的内核配置片段。')
        try:
            extra_text = extra_bytes.decode('utf-8')
        except UnicodeDecodeError as error:
            line = extra_bytes.count(b'\n', 0, error.start) + 1
            die(f'{args.config} 第 {line} 行不是有效的 UTF-8 文本：{error.reason}。'
                f'请用 UTF-8 编码重新保存这个文件后重试。')
        for number, line in enumerate(extra_text.splitlines(), 1):
            if not line.strip() or re.fullmatch(
                    r'(CONFIG_[A-Za-z0-9_]+=.*|# CONFIG_[A-Za-z0-9_]+ is not set|#.*)',
                    line.strip()):
                continue
            die(f'{args.config} 第 {number} 行不是有效的内核配置：{line.strip()}。'
                f'请删除这一行，或改成 CONFIG_XXX=y、CONFIG_XXX=m、'
                f'# CONFIG_XXX is not set 这样的写法。')
        new_fragment = (fragment_bytes.rstrip(b'\n')
                        + encode(f'\n\n# {board_name}（new-board-layer.py 生成）\n')
                        + extra_bytes.strip(b'\n') + b'\n')
        packaging_patch.append(unified(fragment_bytes, new_fragment, fragment_rel))

    # ---- 写出补丁层 ----
    # 所有检查都已在上面完成，这里只写三个小文件。写入失败（权限、磁盘满）时删掉
    # 本次写出的内容，不留下缺 layer.json 的半成品；用户事先建好的空目录保留。
    created = not out.exists()
    try:
        patch_dir = out / 'linux' / soc
        (patch_dir / 'debian').mkdir(parents=True)
        (patch_dir / f'board-{slug}.patch').write_bytes(b''.join(source_patch))
        (patch_dir / 'debian' / f'board-{slug}.patch').write_bytes(b''.join(packaging_patch))
        (out / 'layer.json').write_bytes(encode(json.dumps({
            'name': slug,
            'version_suffix': suffix,
            'components': ['linux'],
            'boards': [soc],
            'maintainer': maintainer,
            'description': f'{board_name} 板级支持，由 packaging/new-board-layer.py 生成',
        }, indent=2, ensure_ascii=False) + '\n'))
    except OSError as error:
        if created:
            shutil.rmtree(out, ignore_errors=True)
        else:
            shutil.rmtree(out / 'linux', ignore_errors=True)
            try:
                (out / 'layer.json').unlink()
            except OSError:
                pass
        die(f'无法把补丁层写到 {out}：{_error_text(error)}。'
            f'请检查 --output 路径和权限，并确认磁盘空间充足。')

    version = f'{sources["upstream_version"]}-{sources["debian_revision"]}{suffix}'
    info(f'已生成补丁层 / Patch layer: {out}')
    compatible_text = (f', compatible[0]: {staged_compatible[0]}'
                       if staged_compatible and staged_compatible[0] else '')
    info(f'  板名 / Board: {board_name} ({dtb}){compatible_text}')
    if soc == 'k3':
        info('  固件板名 / Firmware model: ' + ' | '.join(models))
    else:
        info('  K1 只封装这一份设备树，仅适用于本板。 / This K1 kernel embeds one tree for this board only.')
    info(f'  内核包版本 / Kernel package version: {version}')
    # --output 可以带空格；直接拼进命令会让用户复制后把路径拆成两个参数。
    kernel_output = shlex.quote(f'out/kernel-{soc}-{suffix[1:]}')
    build = f'./builder kernel {soc} --layer {shlex.quote(str(out))}'
    if args.bsp_tag:
        build += f' --bsp-tag {shlex.quote(args.bsp_tag)}'
        if args.from_git:
            build += f' --from-git {shlex.quote(str(args.from_git))}'
        if args.commit:
            build += f' --commit {args.commit}'
    setup = '--offline' if args.offline else '--setup'
    info('在 Debian 13 编译机上选一条命令 / Choose one command for your Debian 13 build machine:')
    info('  # x86-64 (amd64)')
    info(f'  {build} --cross {setup} --jobs 2 --output {kernel_output}')
    info('  # riscv64')
    info(f'  {build} {setup} --jobs 2 --output {kernel_output}')
    info('编好后核对包内设备树 / Check the embedded device trees after building:')
    info(f'  ./builder board {soc} --inspect {kernel_output}')


if __name__ == '__main__':
    main()
