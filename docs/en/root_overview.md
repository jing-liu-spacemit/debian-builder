---
sidebar_position: 1
---

# Debian on SpacemiT

Debian is a community-maintained Linux distribution. SpacemiT provides Debian images for selected K3 and K1 boards. Use the Advanced Package Tool (APT) to install and update Debian packages.

New to the board? [Download and flash an image](image.md), then [create your account on first boot](user_guide/initial_setup_and_sessions.md).

## System architecture

| Layer | Role |
| --- | --- |
| Applications and desktop | Graphical desktop, utilities and applications |
| Debian user space | Services, frameworks, runtimes and libraries |
| Linux kernel | Processes, memory, file systems and devices |
| Boot firmware | Early hardware initialization, supervisor services and operating system startup |

## Software components

The following are common components. Installed packages depend on the image and board. Run `dpkg-query -W` on the device for its inventory.

| Area | Examples |
| --- | --- |
| Desktop applications | GNOME, Chromium, LibreOffice and [other applications](user_guide/software_management.md) |
| Application frameworks | GTK, Qt |
| Multimedia | FFmpeg and GStreamer with hardware acceleration, PipeWire, SpacemiT MPP (C library and examples) |
| Inference | `spacemit-onnxruntime`, `llama.cpp-tools-spacemit` |
| Runtimes | Python, OpenJDK, Node.js |
| Libraries and graphics | glibc, GLib, OpenSSL, OpenCV, Mesa, PowerVR |

### Linux kernel

Linux manages interrupts, timers, processes, memory, file systems, device drivers and networking.

### Boot firmware

The following [boot components](development/firmware_customization.md) run in order.

- The Secondary Program Loader (SPL) initializes hardware and loads the next stages.
- OpenSBI implements the RISC-V Supervisor Binary Interface (SBI) and transfers control to the next stage.
- Unified Extensible Firmware Interface (UEFI) firmware loads the bootloader from the system partition. The bootloader starts Linux.

## Supported devices

### K1

- MUSE Pi Pro

### K3

- Pico-ITX
- CoM260 IFX
