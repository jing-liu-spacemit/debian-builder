---
sidebar_position: 6
---

# 进阶参考

第一次预装应用或编译内核，从[系统定制](../development/index.md#系统定制)开始。以下按已有材料和交付要求查阅。

## 构建环境和版本

- 构建机不能联网，先[备齐工具、源码和签名文件](../development/development_environment.md#离线前要准备什么)。
- 维护 v1.0.1 的驱动修复，使用[配套开发源码](../development/build_kernel.md#用-v101-配套源码重做)。
- 需要逐步调试构建，查看[手工编译内核](../development/kernel_reference.md#手工编译内核)。

## 根文件系统

- 只给现有归档加一个文件，[手工写入出厂版本号](assemble_debian_image.md)。
- 制作命令行系统，先[从 Debian 13 基础包制作根文件系统](build_debian_image.md)，再[用导出结果制作刷机包](import_rootfs.md)。

## 多款产品和批量更新

- 多款板子共享软件包，[维护预装清单](../development/package_lists.md)。
- 每次构建要用相同的设置，[在流水线中制镜](../development/integrate_image.md#在流水线中制镜)。
- 设备已经出厂，[试升级、回退和自建软件源](self_hosted_software_source.md)。
