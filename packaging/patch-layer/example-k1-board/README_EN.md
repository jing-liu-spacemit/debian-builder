[简体中文](README.md)

# K1 device tree example

The [input file](input/k1-acme-muse.dts) keeps the MUSE Pi Pro hardware description and changes only `model` to `acme k1 muse pi pro`. Acme is a fictional manufacturer.

Use this example to check the new name. K1 embeds just one device tree, so omit `--firmware-model`. If you changed pins, supplies or buses, update the nodes to match the actual circuit.

[Generate patches and check the embedded model](../../../docs/en/development/board_adaptation.md#k1-example) · [K1 kernel packaging](../../linux/k1/README_EN.md)
