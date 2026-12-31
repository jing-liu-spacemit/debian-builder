---
sidebar_position: 2
---

# 应用及软件管理

## 常用应用简介

按 `Super` 键打开活动概览，输入应用名称进行搜索，也可以点击 **显示应用程序** 浏览应用列表。常用应用见下表，实际安装情况以所用镜像和软件包为准。

| 应用和用途 | 软件包名 |
| --- | --- |
| **文件（Nautilus）**　浏览文件和目录，访问可移动介质 | `nautilus` |
| **文本编辑器（GNOME Text Editor）**　打开和编辑纯文本文件 | `gnome-text-editor` |
| **网页（GNOME Web）**　浏览网页，管理书签和浏览历史 | `epiphany-browser` |
| **文档查看器（Evince）**　阅读便携式文档格式（Portable Document Format，PDF）等文件 | `evince` |
| **图像查看器（Loupe）**　浏览、缩放和旋转图片 | `loupe` |
| **视频播放器（mpv）**　播放本地视频和音频文件 | `mpv` |
| **相机（Snapshot）**　使用摄像头拍照和录制视频 | `gnome-snapshot` |
| **音乐（GNOME Music）**　浏览和播放本地音乐库 | `gnome-music` |
| **文档扫描仪（Simple Scan）**　扫描纸质文档并保存为 PDF 或图片 | `simple-scan` |
| **归档管理器（File Roller）**　创建、打开和解压归档文件 | `file-roller` |
| **计算器（GNOME Calculator）**　执行日常和科学计算 | `gnome-calculator` |
| **日历（GNOME Calendar）**　查看日程并创建事件 | `gnome-calendar` |
| **时钟（GNOME Clocks）**　查看世界时钟，使用闹钟、秒表和计时器 | `gnome-clocks` |
| **字体（GNOME Fonts）**　预览和安装字体 | `gnome-font-viewer` |
| **字符（GNOME Characters）**　查找并复制特殊字符和表情符号 | `gnome-characters` |
| **终端（GNOME Terminal）**　在带标签页的终端窗口中运行命令 | `gnome-terminal` |
| **控制台（GNOME Console）**　在简洁的终端界面中运行命令 | `gnome-console` |
| **磁盘（GNOME Disks）**　查看存储设备及分区，挂载或格式化介质 | `gnome-disk-utility` |
| **磁盘使用分析器（Baobab）**　分析目录和磁盘的空间占用 | `baobab` |
| **系统监视器（GNOME System Monitor）**　查看进程、处理器、内存和网络使用情况 | `gnome-system-monitor` |
| **日志（GNOME Logs）**　浏览系统日志以排查问题 | `gnome-logs` |
| **软件（GNOME Software）**　浏览和管理可用的图形应用 | `gnome-software` |
| **LibreOffice Writer**　编辑和排版文档 | `libreoffice-writer` |
| **LibreOffice Calc**　编辑电子表格并处理数据 | `libreoffice-calc` |
| **LibreOffice Impress**　制作和放映演示文稿 | `libreoffice-impress` |

如果系统已安装 GNOME **软件** 应用，可在应用列表中搜索 **软件**，通过图形界面浏览和安装可用应用。如果没有这个入口，可按下文使用命令行工具。

## 管理软件包

APT（Advanced Package Tool，高级软件包工具）从配置的软件源获取索引，负责安装、升级和移除软件包，并处理依赖关系。执行变更前，先检查它列出的待安装、升级和删除的软件包。

用 `apt help` 查看帮助，`apt` 命令详情请参考 Debian 13 的 [官方手册页](https://manpages.debian.org/trixie/apt/apt.8.en.html)。

![APT 帮助信息](static/aptHelp.png)

要查看已安装版本和软件源提供的候选版本，可在终端执行以下命令。

```bash
dpkg-query -W nautilus
apt-cache policy nautilus
```

定制产品升级前先核对适用的软件源。用示例包演练升级和降级，见[自建软件源](../system_integration/self_hosted_software_source.md)。
