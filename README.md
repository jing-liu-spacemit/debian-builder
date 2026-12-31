[简体中文](README_CN.md)

# Customize Debian 13 for K3 and K1

Use `./builder` on your computer to build kernel packages, system images or boot firmware. If the board already boots, you can usually keep its firmware when adding an app or a driver.

## Try a preview

Open Bash in this repository on Debian 13 with Git and Python 3 installed. To get a fresh copy, [clone the builder and check its version](docs/en/development/development_environment.md).

```bash
./builder --version
./builder image k3 --release v1.0 --demo --dry-run
```

The example uses the v1.0 desktop archive. Look for `k3 v1.0 -> out/k3/acme-app.tar.gz` and `acme-release=1.1`. For K1, replace `k3` with `k1`. The preview runs as a regular user without downloading files or writing to the board.

## What do you want to do next?

- **Preinstall an application.** [Add your application to the desktop image with `--deb`](docs/en/development/integrate_image.md#preinstall-your-application-in-the-image).
- **Add a driver.** [Build a kernel and test it on the board](docs/en/development/build_kernel.md).
- **Bring up a custom board.** [Start with the boot log](docs/en/development/index.md#what-changed-on-your-board).
- **Work offline, build a root filesystem or roll out updates.** See [advanced topics](docs/en/system_integration/index.md).

Run `./builder --help` to list commands. If a build fails, [check the log and retry](docs/en/development/package_lists.md#if-a-build-fails).

For file formats and test commands, see [packaging and patches](packaging/README_EN.md), [the archive tool](customer-archive/README_EN.md) and [tests](packaging/tests/README_EN.md).
