---
sidebar_position: 2
---

# Applications and package management

## Find an application

Press `Super` and enter a name in the overview, or select **Show Apps**. Availability varies with the image and installed packages.

| Application and purpose | Package |
| --- | --- |
| **Files (Nautilus)** — Browse folders and removable media | `nautilus` |
| **GNOME Text Editor** — Edit plain text | `gnome-text-editor` |
| **Web (Epiphany)** — Browse websites and manage bookmarks | `epiphany-browser` |
| **Evince** — Read documents | `evince` |
| **Loupe** — View and rotate images | `loupe` |
| **mpv** — Play local video and audio | `mpv` |
| **Snapshot** — Take photos and record video | `gnome-snapshot` |
| **GNOME Music** — Browse a local music library | `gnome-music` |
| **Document Scanner** — Scan documents | `simple-scan` |
| **File Roller** — Create and extract archives | `file-roller` |
| **Calculator** — Perform calculations | `gnome-calculator` |
| **Calendar** — Manage events | `gnome-calendar` |
| **Clocks** — Set alarms and timers | `gnome-clocks` |
| **Fonts** — Preview and install fonts | `gnome-font-viewer` |
| **Characters** — Find symbols and characters | `gnome-characters` |
| **GNOME Terminal** — Run commands in tabs | `gnome-terminal` |
| **GNOME Console** — Run commands in a terminal | `gnome-console` |
| **Disks** — Inspect drives and partitions | `gnome-disk-utility` |
| **Disk Usage Analyzer** — Check space usage | `baobab` |
| **System Monitor** — Inspect processes and resource use | `gnome-system-monitor` |
| **Logs** — Read system logs | `gnome-logs` |
| **Software** — Browse graphical applications | `gnome-software` |
| **LibreOffice Writer** — Edit documents | `libreoffice-writer` |
| **LibreOffice Calc** — Edit spreadsheets | `libreoffice-calc` |
| **LibreOffice Impress** — Create presentations | `libreoffice-impress` |

Use **Software** if installed, or manage packages from the terminal.

## Manage packages

The Advanced Package Tool (APT) downloads package indexes, installs and upgrades software, removes packages and resolves dependencies. Use `apt help` or see the [Debian 13 manual](https://manpages.debian.org/trixie/apt/apt.8.en.html).

To inspect a package, check the installed version and the version the repository offers.

```bash
dpkg-query -W nautilus
apt-cache policy nautilus
```

For a customized product, check the supported update source before upgrading. See [hosting a repository](../system_integration/self_hosted_software_source.md) to practice upgrading and downgrading an example package.
