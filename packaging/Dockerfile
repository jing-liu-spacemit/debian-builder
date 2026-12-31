# Debian 13 riscv64 开发环境：编译内核、集成镜像。
#
# 三种用法，用的是同一份文件：
#   - SpacemiT Studio：在「我的镜像 → 新建镜像」里粘贴本文件内容构建，申请实例时选择它；
#   - K3 板卡：docker build -t debian-builder-env -f packaging/Dockerfile .
#   - x86 主机：先启用 QEMU 用户态仿真，再加 --platform linux/riscv64 构建。
# 构建很慢或访问 deb.debian.org 不稳定时，把下面 DEBIAN_MIRROR 的默认值换成就近的
# Debian 镜像站，例如 http://mirrors.ustc.edu.cn/debian。
#
# 这里装好工具、Debian 官方内核的构建依赖和 SpacemiT 内核额外需要的 Rust 工具链。
# 内核版本更新后如果又多出依赖，packaging/build-kernel.sh 会按生成的 debian/control
# 自动补装，所以本文件不必随内核版本修改。

FROM debian:13-slim

ARG DEBIAN_MIRROR=http://deb.debian.org/debian

# new-board-layer.py 用与内核构建相同的 gcc -E（或 cpp）+ dtc 流程编译板级
# 设备树。这里显式安装 gcc 和 cpp：脚本按不带版本号的命令名查找，而 build-dep 装进的
# flex 只是通过 Recommends 间接带上编译器，不能依赖。device-tree-compiler 提供 dtc，
# 缺少它脚本只能提示安装，无法生成补丁层。
RUN set -eux; \
    if [ "$DEBIAN_MIRROR" != "http://deb.debian.org/debian" ]; then \
        sed -i "s|http://deb.debian.org/debian|$DEBIAN_MIRROR|g" /etc/apt/sources.list.d/debian.sources; \
    fi; \
    sed -i 's/^Types: deb$/Types: deb deb-src/' /etc/apt/sources.list.d/debian.sources; \
    apt-get -o Acquire::Retries=5 update; \
    DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        ca-certificates curl git sudo procps make python3 dpkg-dev devscripts fakeroot quilt \
        python3-jinja2 python3-dacite kernel-wedge device-tree-compiler gcc cpp \
        python3-pefile python3-pyelftools python3-zstandard \
        e2fsprogs gpg gpgv xz-utils zstd pigz ccache jq openssl rsync \
        rustc rust-src bindgen gcc-14-for-host lz4; \
    DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=5 build-dep -y linux; \
    apt-get clean; \
    rm -rf /var/lib/apt/lists/*

RUN test "$(dpkg --print-architecture)" = riscv64 \
    && . /etc/os-release && test "$ID" = debian && test "$VERSION_ID" = 13 \
    && command -v dpkg-buildpackage && command -v kernel-wedge && command -v debugfs \
    && command -v gcc && command -v cpp && command -v dtc \
    && command -v rsync && command -v jq && command -v openssl \
    && python3 -c 'import jinja2, dacite, pefile, elftools, zstandard'

ENV LANG=C.UTF-8
