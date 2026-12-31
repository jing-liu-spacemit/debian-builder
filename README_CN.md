[English](README.md)

# 为 K3 和 K1 定制 Debian 13

在电脑上用 `./builder` 生成内核包、系统刷机包或启动固件。板子已经能启动，只需加应用或驱动时，可以沿用现有固件。

## 先试一次预览

在装有 Git 和 Python 3 的 Debian 13 电脑上，用 Bash 进入本仓库。首次下载请先[克隆和核对版本](docs/zh/development/development_environment.md)。

```bash
./builder --version
./builder image k3 --release v1.0 --demo --dry-run
```

示例沿用 v1.0 桌面系统包。预览显示 `k3 v1.0 -> out/k3/acme-app.tar.gz` 和 `acme-release=1.1`。K1 把 `k3` 改成 `k1`。这一步无需管理员权限，不下载镜像，也不写板。

## 接下来想做什么？

- **预装应用**　[用 `--deb` 将自己的应用添加到桌面镜像](docs/zh/development/integrate_image.md#在镜像中预装自己的应用)。
- **加驱动**　[编译内核并在板上试装](docs/zh/development/build_kernel.md)。
- **适配自研板**　[先看启动日志](docs/zh/development/index.md#我的板子和参考板不一样)。
- **离线构建、自制根文件系统或批量升级**　查[进阶参考](docs/zh/system_integration/index.md)。

用 `./builder --help` 查看命令。构建失败时先[查日志和重试](docs/zh/development/package_lists.md#构建失败后怎么办)。

需要查文件格式时，看 [打包规则和补丁](packaging/README.md)、[软件源工具](customer-archive/README.md)和[测试方法](packaging/tests/README.md)。
