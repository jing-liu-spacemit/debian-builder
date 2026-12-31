---
sidebar_position: 4
---

# Update an application and host a repository

Acme is a fictional manufacturer. Its boards shipped with the sample application `acme-release 1.1`. Before releasing 1.2, try the upgrade on one board and check that you can reinstall the previous version. For a few devices, copying the packages may be enough. Continue to the server setup if you want to update a fleet online.

## Try it on one board

Copy both `.deb` files and `SHA256SUMS` from the [sample packages](../development/integrate_image.md#build-the-sample-packages) directory to `~/acme-packages` on the test board. Adjust the first line if you use another directory.

```bash
PKG_DIR="$HOME/acme-packages"
cd "$PKG_DIR" && sha256sum -c SHA256SUMS
```

Once both files show `OK`, install the shipping version. Skip this step if 1.1 is already installed.

```bash
sudo apt-get install ./acme-release_1.1_all.deb
cat /usr/share/acme-release/version
```

Expect `1.1`. Now upgrade the package.

```bash
sudo apt-get install ./acme-release_1.2_all.deb
dpkg-query -W acme-release
cat /usr/share/acme-release/version
```

After seeing `1.2`, restore 1.1.

```bash
sudo apt-get install --allow-downgrades ./acme-release_1.1_all.deb
dpkg-query -W acme-release
cat /usr/share/acme-release/version
```

The output should now be `1.1`. For a real application, also check that the previous version can read any data written by the new version.

## When to host a repository

The following example uses aptly to mirror the upstream board packages and include your applications and kernels. A snapshot of each release lets you switch between versions. This example downloads binaries and sources for two components. Start on a dedicated test server.

Keep the official Debian repositories, updates and security repositories enabled. Maintain [boot firmware](../development/firmware_updates.md) separately.

**Want to try this on your own computer first?** The builder includes a Debian 13 container exercise in `customer-archive/README_EN.md`. For a publish and rollback exercise, append `--mirror https://archive2.spacemit.com/debian` to `bash /s/rehearse.sh` inside the container. The mirror may carry older packages. Use this run to test the process only. Check package versions and signatures against the intended upstream before release.

## Prepare keys on the repository server

Install `aptly`, `gnupg`, `gpgv` and `curl` on a separate test server. This example uses aptly 1.6 with the default `$HOME/.aptly` directory under a dedicated regular account. Run the server commands in order in one Bash session, starting in an empty working directory. Copy both `.deb` files and `SHA256SUMS` to `~/acme-packages` on this server. Adjust `PKG_DIR` if you use a different location. Check storage capacity before mirroring both components, including binaries and sources.

Download and check the [upstream public key](../image.md#verify-downloads). Use it only to verify the upstream indexes.

```bash
set -eu
PKG_DIR="$HOME/acme-packages"
(cd "$PKG_DIR" && sha256sum -c SHA256SUMS)
if [ ! -e spacemit-rva22.gpg ]; then
    curl -q -fsSL --proto '=https' --remove-on-error \
        https://archive2.spacemit.com/debian/spacemit-rva22.gpg \
        -o spacemit-rva22.gpg
fi
echo '2dc5158e12da241b8ce387ef410cbda3cc577149b3d114d4b3234952840e3543  spacemit-rva22.gpg' | sha256sum -c -
```

Generate a signing key for the test repository. Replace `ACME` and the example address with your organization’s name and email address. Set a passphrase when prompted. Provide the public key and expected fingerprint to device administrators through a trusted independent channel. Back up the private key securely and plan a rotation before expiry. Use a controlled production signing environment. Distribute only public keys through web directories, images and source repositories.

```bash
SIGNING_EMAIL=archive@acme.example
gpg --quick-generate-key "ACME Archive <$SIGNING_EMAIL>" rsa4096 sign 2y
GPG_KEY=$(gpg --list-secret-keys --with-colons "$SIGNING_EMAIL" |
    awk -F: '$1=="fpr" {print $10; exit}')
test -n "$GPG_KEY"
gpg --export "$GPG_KEY" > acme-archive.gpg
gpg --show-keys --fingerprint acme-archive.gpg
```

<details>
<summary>Prefer the repository script included with the builder?</summary>

Use the script if you want to keep your published applications when rolling back an upstream kernel. To roll back applications and kernels together, skip ahead to the manual example. Choose one workflow.

Install `python3` on the test server and put the [matching builder](../development/development_environment.md) in `~/debian-builder`. Keep the same terminal open and use the keys you just prepared. First, mirror the upstream repository and add version 1.1.

```bash
ARCHIVE="$HOME/debian-builder/customer-archive/customer-archive.sh"
test -x "$ARCHIVE"
gpg --no-default-keyring --keyring trustedkeys.gpg --import spacemit-rva22.gpg
export CUSTOMER_GPG_KEY="$GPG_KEY"
export CUSTOMER_DATE=$(date +%Y%m%d)
"$ARCHIVE" mirror
"$ARCHIVE" add "$PKG_DIR/acme-release_1.1_all.deb"
```

Check the package names and versions, then sign and publish to `$HOME/.aptly/public/debian/`. Record `CUSTOMER_DATE`, which identifies the upstream snapshot.

```bash
"$ARCHIVE" publish
gpgv --keyring "$PWD/acme-archive.gpg" \
    "$HOME/.aptly/public/debian/dists/acme-trixie/InRelease"
```

Serve the `debian/` directory over the web. Follow [the test board setup](#configure-a-test-system), replacing `Suites: trixie` with `Suites: acme-trixie`. On the board, check that `apt-cache policy acme-release` lists `1.1` as the candidate.

To update only the application, return to the server. Reuse `CUSTOMER_DATE` and skip the mirror step.

```bash
"$ARCHIVE" add "$PKG_DIR/acme-release_1.2_all.deb"
"$ARCHIVE" publish
```

On the board, run `sudo apt-get --error-on=any update`. Check that the candidate is now `1.2`. To pick up upstream changes on a later day, set a new `CUSTOMER_DATE` and run `mirror` and `publish`.

If the upstream update causes a problem, replace the example date below with the snapshot date you recorded earlier. After a successful rollback, the second line updates the date in this shell so your next application release keeps the working upstream packages.

```bash
previous=20261220
"$ARCHIVE" rollback "$previous" && export CUSTOMER_DATE="$previous"
```

In a new terminal, run `aptly publish list` and set `CUSTOMER_DATE` to the date after `upstream-non-free-firmware-`. Restore the signing key fingerprint (`CUSTOMER_GPG_KEY`) and both paths (`ARCHIVE` and `PKG_DIR`). Published applications stay available and pending packages remain unpublished. Downgrade installed packages separately on each device.

Skip the manual `freeze_release` and `switch_release` functions below when using the script.

</details>

## Create mirrors and the first snapshot

Once, create separate mirrors for `main` and `non-free-firmware` and a repository for your own packages. The example uses the stable board support suite. Its contents change, so record the exact versions synchronized each time.

For an `x509` error, check the system clock, certificate chain and trusted root certificates before retrying. The `UPSTREAM` below is the primary board repository. The mirror supplies the same archive public key, but package versions can differ.

```bash
set -eu
KEYRING="$PWD/spacemit-rva22.gpg"
UPSTREAM=https://archive.spacemit.com/debian
for c in main non-free-firmware; do
    aptly mirror create -architectures=riscv64 -with-sources -keyring="$KEYRING" \
        "acme-upstream-$c" "$UPSTREAM" trixie-rva22-stable "$c"
done
aptly repo create -distribution=trixie -component=main acme-own
```

Use new snapshots for every release. This function synchronizes both components, merges your packages into `main` and keeps a separate `non-free-firmware` snapshot. Save `FIRST` and later identifiers with your package inventory. If a name already exists, choose an unused identifier.

```bash
freeze_release() {
    : "${PKG_DIR:?Set PKG_DIR}" "${KEYRING:?Set KEYRING}"
    release=$1
    version=$2
    (cd "$PKG_DIR" && sha256sum -c SHA256SUMS)
    aptly repo add acme-own "$PKG_DIR/acme-release_${version}_all.deb"
    for c in main non-free-firmware; do
        aptly mirror update -keyring="$KEYRING" "acme-upstream-$c"
        aptly snapshot create "acme-upstream-$c-$release" from mirror "acme-upstream-$c"
    done
    aptly snapshot create "acme-own-$release" from repo acme-own
    aptly snapshot merge -latest "acme-$release" \
        "acme-upstream-main-$release" "acme-own-$release"
    aptly snapshot show -with-packages "acme-$release" | grep acme-release
}
FIRST=$(date -u +%Y%m%dT%H%M%SZ)
echo "$FIRST"
freeze_release "$FIRST" 1.1
```

Check the kernel, application versions and provenance. `-latest` selects the higher version. Reapply your patches and increase your package version when upstream overtakes it. Never silently replace content under the same name, version and architecture.

## Publish to the test directory

Generate a signed directory locally. Keep the components in the same order as their snapshots. Use `publish snapshot` once and `publish switch` for subsequent changes.

```bash
aptly publish snapshot -distribution=trixie -architectures=riscv64,source \
    -component=main,non-free-firmware -origin=ACME -label='ACME Debian' \
    -gpg-key="$GPG_KEY" "acme-$FIRST" "acme-upstream-non-free-firmware-$FIRST" debian
gpgv --keyring "$PWD/acme-archive.gpg" "$HOME/.aptly/public/debian/dists/trixie/InRelease"
```

Serve only `$HOME/.aptly/public/debian/` at `https://repo.acme.example/debian/`. Replace the example address with your site. From a device, check access to `dists/trixie/InRelease` and the packages under `pool/`.

## Configure a test system

Save this as `acme.sources` with your actual address. Keep Debian’s official and security sources. If you fully mirror the board support repository, back up its configuration and disable the duplicate board source only after checking your mirror.

```deb822
Types: deb deb-src
URIs: https://repo.acme.example/debian
Suites: trixie
Components: main non-free-firmware
Architectures: riscv64
Signed-By: /usr/share/keyrings/acme-archive.gpg
```

Copy `acme.sources` and `acme-archive.gpg` to a test board. Use `gpg --show-keys --fingerprint acme-archive.gpg` to inspect the key. Set `EXPECTED_FINGERPRINT` to the full public key fingerprint obtained through a trusted channel, in uppercase without spaces. The commands expect only that primary key and its subkeys. `Signed-By` limits trust in this key to this repository.

```bash
(
set -eu
observed=$(gpg --show-keys --with-colons acme-archive.gpg |
    awk -F: '$1 == "pub" {want = 1} want && $1 == "fpr" {print $10; want = 0}')
test "$observed" = "${EXPECTED_FINGERPRINT:?Set EXPECTED_FINGERPRINT}"
sudo install -D -m 0644 acme-archive.gpg /usr/share/keyrings/acme-archive.gpg
sudo install -D -m 0644 acme.sources /etc/apt/sources.list.d/acme.sources
sudo apt-get --error-on=any update
apt-cache policy acme-release
sudo apt-get install acme-release=1.1
cat /usr/share/acme-release/version
)
```

To use the repository in a [custom root file system](build_debian_image.md), verify the key against the same fingerprint on the host and place both files in the build container’s `/work` after installing the base system and before exporting it. Run this inside the container in place of configuring the upstream board repository. For K1, replace both occurrences of `linux-image-k3-uefi` with `linux-image-k1`.

```bash
(
    set -eu
    test "${ROOT:?Set ROOT}" = /work/debian-rootfs
    export TMPDIR=/tmp TMP=/tmp TEMP=/tmp
    test -d "$ROOT/etc/apt"
    install -D -m 0644 /work/acme-archive.gpg "$ROOT/usr/share/keyrings/acme-archive.gpg"
    install -D -m 0644 /work/acme.sources "$ROOT/etc/apt/sources.list.d/acme.sources"
    chroot "$ROOT" apt-get --error-on=any update
    chroot "$ROOT" apt-cache policy acme-release linux-image-k3-uefi
    mount -t proc proc "$ROOT/proc"
    trap 'umount "$ROOT/proc"' EXIT
    chroot "$ROOT" apt-get -o Dpkg::Use-Pty=0 install zstd acme-release=1.1 linux-image-k3-uefi
)
```

Use the [reference kernel checks](build_debian_image.md#install-the-reference-kernel) to verify the package status and boot files.
Then [create a login and export](build_debian_image.md#prepare-the-first-login).

When you [build the flashable image](import_rootfs.md), the builder supplies the K1 auxiliary firmware and hook from the reference system if both are missing.

<details>
<summary>Can customers download the exact source for the kernel you ship?</summary>

**Run this check when your repository publishes matching sources.** Skip it for application-only updates. The v1.0.1 K3 image uses `+spacemit21`. The separate `kernel-k3` kit contains the `+spacemit21+dev1` development version and a `.orig.tar.xz` archive. Before shipping the reference kernel, confirm with the supplier how to obtain the corresponding `+spacemit21` sources. Downloading the development kit does not establish availability of the reference sources.

Install the target kernel on a test board. Enable only your own board repository alongside the official Debian repositories and security updates. Make sure `Types` above includes `deb-src`. Refresh the package lists and run these commands as a regular user. On K1, set `image` to `linux-image-k1`.

```bash
(
set -eu
image=linux-image-k3-uefi
spec=$(dpkg-query -W -f='${source:Package}=${source:Version}' "$image")
dest=$(mktemp -d "$HOME/kernel-source.XXXXXX")
printf '%s -> %s\n' "$spec" "$dest"
cd "$dest"
apt-get --only-source --download-only source "$spec"
ls -1
)
```

The first line shows the source package name and version for the installed package, followed by the download directory. Check that the downloads come from your server. Check the upstream source and Debian packaging archives against the file names and checksums in the `.dsc`.

If you see `Can not find version`, check the source index for the version on the first line. For a 404, check that the server still hosts every file listed in the index, including the original source archive shared with older versions. Ask the upstream provider for any missing files for that version. To start testing a driver change in the meantime, [build the kernel with the builder](../development/build_kernel.md).

</details>

## Upgrade and roll back

In the original server session, prepare a second set of snapshots. Inspect the diff first, including any upstream kernel and driver changes.

```bash
NEXT=$(date -u +%Y%m%dT%H%M%SZ)
test "$NEXT" != "$FIRST"
echo "$NEXT"
freeze_release "$NEXT" 1.2
aptly snapshot diff "acme-$FIRST" "acme-$NEXT"
aptly snapshot diff "acme-upstream-non-free-firmware-$FIRST" "acme-upstream-non-free-firmware-$NEXT"
```

After reviewing the changes, switch the test directory on the server and verify the new signature.

```bash
switch_release() {
    aptly publish switch -component=main,non-free-firmware -gpg-key="$GPG_KEY" \
        trixie debian "acme-$1" "acme-upstream-non-free-firmware-$1"
    gpgv --keyring "$PWD/acme-archive.gpg" "$HOME/.aptly/public/debian/dists/trixie/InRelease"
}
switch_release "$NEXT"
```

On the test board, refresh the indexes and confirm that version `1.2` is installed.

```bash
sudo apt-get --error-on=any update
apt-cache policy acme-release
sudo apt-get install acme-release=1.2
dpkg-query -W acme-release
cat /usr/share/acme-release/version
```

For rollback, restore both components of the first release on the server.

```bash
switch_release "$FIRST"
```

Switching snapshots changes the available versions. The installed package remains at `1.2`. Confirm that `1.1` is available before explicitly downgrading and checking the file.

```bash
sudo apt-get --error-on=any update
apt-cache policy acme-release
sudo apt-get install --allow-downgrades acme-release=1.1
dpkg-query -W acme-release
cat /usr/share/acme-release/version
```

For applications that change data formats, verify backups and restoration before rolling back. For kernels, retain a working previous kernel or system archive and follow the [kernel testing and recovery steps](../development/build_kernel.md). Expand the rollout only after successful testing.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Signature error | Check the signing fingerprint, `Signed-By` path, file permissions and device clock. Keep signature checks enabled. |
| Package unavailable | Check the `.sources` suffix, suite, components, architecture and `apt-cache policy`. Verify publication of the new snapshot. |
| The board still sees the previous release | Check both components with `aptly publish list`, then check the `InRelease` served to the board. A local test server may treat two updates in one second as identical. Wait at least a second before republishing to the test server and refreshing the index. |
| Upstream version installed | Compare versions, priorities and duplicate repositories. Update kernel metapackages and versioned packages together. |
| Missing peripheral firmware | Publish `non-free-firmware` and enable it on the device. |
