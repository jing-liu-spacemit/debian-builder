---
sidebar_position: 1
---

# 简介

**Debian** 是由社区维护的 Linux 发行版。进迭时空（SpacemiT）为 K1 和 K3 平台的部分设备提供 Debian 镜像，可用于日常办公、软件开发和设备调试。系统使用标准的 `.deb` 软件包格式，通过 APT（Advanced Package Tool，高级软件包工具）安装和更新软件。

第一次使用开发板？先[下载并刷入镜像](image.md)，再按[首次启动](user_guide/initial_setup_and_sessions.md)建立自己的账号。

## 系统架构

| 层级 | 说明 |
| --- | --- |
| 应用与桌面环境 | 提供图形桌面、系统工具和应用程序。 |
| Debian 用户空间 | 提供系统服务、应用框架、运行时和基础库。 |
| Linux 内核 | 管理进程、内存、文件系统和硬件设备。 |
| 底层固件 | 负责早期硬件初始化、监管态服务和操作系统引导。 |

## 软件组件

以下列出平台常用组件。预装内容取决于镜像版本和板型，可在设备上用 `dpkg-query -W` 核对。

| 类别 | 示例 |
| --- | --- |
| 桌面应用 | GNOME、Chromium、LibreOffice，其他应用见[应用及软件管理](user_guide/software_management.md) |
| 应用框架 | GTK、Qt |
| 多媒体 | 支持硬件加速的 FFmpeg 和 GStreamer、PipeWire、进迭时空多媒体处理平台 MPP（含 C 语言接口和示例） |
| 人工智能推理 | `spacemit-onnxruntime`、`llama.cpp-tools-spacemit` |
| 运行时 | Python、OpenJDK、Node.js |
| 库和图形支持 | glibc、GLib、OpenSSL、OpenCV、Mesa、PowerVR |

### Linux 内核

Linux 内核负责中断和时钟、进程、内存、文件系统、设备驱动和网络协议栈。

### 底层固件

[启动固件](development/firmware_customization.md)按设备上电顺序完成以下工作。

- **SPL**（Secondary Program Loader，第二阶段程序加载器）完成早期硬件初始化，加载后续启动组件。
- **OpenSBI** 提供 RISC-V 监管态二进制接口（Supervisor Binary Interface，SBI），将启动控制权交给下一阶段。
- **UEFI**（Unified Extensible Firmware Interface，统一可扩展固件接口）固件从启动介质的系统分区加载引导程序，再由引导程序启动 Linux 内核。

## 支持的设备

### K1

- MUSE Pi Pro

### K3

- Pico-ITX
- CoM260 IFX
