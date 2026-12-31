[简体中文](README.md)

# K3 device tree and Ethernet example

Acme is a fictional manufacturer. The `Acme K3 Box` example uses a Pico-ITX hardware description and adds the driver for an ASIX AX88172 Ethernet adapter.

| Input | What to check |
| --- | --- |
| [Board description](input/k3-acme-box.dts) | The board has its own `model` and first `compatible` value (`acme,k3-box`) |
| [Driver configuration](input/kernel.config) | `CONFIG_USB_NET_AX8817X=m` selects the `asix` module |
| [Sample patches](layer/layer.json) | `linux/k3/` adds the device tree. `linux/k3/debian/` updates the packaging list, model mapping and kernel configuration |

Use `layer/` for comparison. When you switch kernel sources, regenerate patches from `input/` with the same sources you will build.

[Generate patches, build and check the driver](../../../docs/en/development/board_adaptation.md#k3-example) · [Why the reference model might still appear](../../../docs/en/development/board_adaptation.md#how-the-boot-stub-selects-a-device-tree)
