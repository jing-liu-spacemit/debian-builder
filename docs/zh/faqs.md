---
sidebar_position: 7
---

# 常见问题

## 更新系统前必须刷固件吗？

板上已有兼容固件时，只需写入系统包。首次安装、板型或存储布局发生变化、修复早期启动问题时，先核对[系统包和固件包的适用范围](image.md)。刷写前备份数据并确认可恢复。

## 基于 K3 或 K1 设计新板，从哪一步开始？

串口在内存初始化时就停止，先查[早期启动阶段](development/firmware_customization.md)。能进入引导菜单但内核使用了错误的设备树，查[板型选择](development/board_adaptation.md)。能登录且只需增加应用，直接[预装软件包](development/integrate_image.md)。

## 为什么看起来还在用旧内核？

先用 `findmnt /` 确定启动盘，再核对 `uname -r` 和 `dpkg-query -W "linux-image-$(uname -r)"`。包版本变化后运行内核的名称可能不变。对照[版本表](development/index.md)检查是否已重启、是否选择了预期的引导项。

## 为什么源码仓库里缺少制作脚本？

按[开发环境](development/development_environment.md)核对完整提交和 `packaging/` 目录。自行编译启动固件还需要[独立的板级源码和打包目录](development/firmware_customization.md)。缺少配套材料时先向供应商取得对应版本。

## fwupd 没有列出更新怎么办？

对照[查询结果](image.md#在系统中查询固件更新)分三种情况检查。

- **找不到组件。** 先核对当前固件版本，以及这款板是否提供该组件的更新功能。
- **刷新报错。** 核对网络、系统时间和软件源状态。刷新成功后再查。
- **刷新成功，但没有新版。** 检查板型和已安装版本。厂商可能还没有公开适用的版本。日常使用请保持测试源关闭。

## 能从自己的流水线只更新一款板子吗？

可以。假设产品有 A、B 两款，想让 A 款收到更新，就给固件包指定 A 款独有的硬件标识。要限定谁能发布，还要单独设置账号和签名权限。具体做法见[上传和验证示例](development/firmware_updates.md)。

## 恢复旧快照后，为什么设备上的程序仍然是新版？

切换快照改变的是软件源。核对可用的旧版本和数据兼容性，再按[软件包降级步骤](system_integration/self_hosted_software_source.md)回退。启动失败时请先按[启动排查与恢复](system_integration/assemble_debian_image.md#启动排查与恢复)定位故障。
