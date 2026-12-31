---
sidebar_position: 6
---

# Advanced topics

For your first application or kernel build, start with [system customization](../development/index.md#customize-the-system). Use these guides for specific build or deployment requirements.

## Build environments and versions

- Working offline? [Prepare the tools, sources and signed files](../development/development_environment.md#preparing-to-work-offline).
- Maintaining the driver fixes from v1.0.1? [Use the matching development sources](../development/build_kernel.md#repeat-the-build-with-the-v101-sources).
- Debugging a build step by step? [Build the kernel by hand](../development/kernel_reference.md#build-the-kernel-by-hand).

## Root filesystems

- To add a single file, [write a version string into the archive by hand](assemble_debian_image.md).
- For a command-line system, [build a root filesystem from Debian 13 packages](build_debian_image.md), then [turn the exported archive into a flashable image](import_rootfs.md).

## Multiple products and fleet updates

- For packages shared across products, [maintain package lists](../development/package_lists.md).
- To reuse build settings, [build images in a pipeline](../development/integrate_image.md#build-in-a-ci-job).
- For deployed boards, [test an upgrade and rollback before hosting a repository](self_hosted_software_source.md).
