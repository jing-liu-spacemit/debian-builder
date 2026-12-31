[English](README_EN.md)

# 在本机试用软件源工具

[建站、发布和设备升级](../docs/zh/system_integration/self_hosted_software_source.md)的完整步骤见开发指南。这里可以先用临时容器试一次，不需要服务器、开发板或正式签名密钥。Acme 是虚构的示例厂商。

## 试一次发布和回退

在制作器根目录用 Bash 运行。需要 Docker、`base64`、`sha256sum`、`debian:13` 镜像和网络。先[核对公钥摘要](../docs/zh/image.md#校验下载)。下方命令解码随制作器提供的公钥，核对后只读挂到容器的 `/in`。

演练从备用站读取签名索引，只下载 K3 内核元包。备用站的版本可能落后。这个例子不会下载完整内核、依赖或源码，也不会改动设备上的软件源。

```bash
(
    set -euo pipefail
    keys=$(mktemp -d)
    cleanup_keys() {
        for key in "$keys/spacemit-rva22.gpg" "$keys/approved.crt"; do
            if [ -f "$key" ]; then unlink "$key"; fi
        done
        rmdir "$keys"
    }
    trap cleanup_keys EXIT
    base64 --decode packaging/lib/spacemit-rva22.gpg.b64 > "$keys/spacemit-rva22.gpg"
    echo "2dc5158e12da241b8ce387ef410cbda3cc577149b3d114d4b3234952840e3543  $keys/spacemit-rva22.gpg" | sha256sum -c -
    docker run --rm \
        -v "$PWD/customer-archive:/s:ro" \
        -v "$keys:/in:ro" \
        debian:13 bash /s/rehearse.sh --mirror https://archive2.spacemit.com/debian
)
```

最后一行应为 `REHEARSAL_OK`。演练用临时密钥在容器内签名和发布。看到 `Verified customer package`，说明客户端从自建源下载的替换元包与提交的文件逐字节相同。测试客户端的应用候选版本先是 `acme-config 1.0.0`，再变成 `1.1.0`。把 `1.2.0` 加入待发布仓库并回退上游后，客户端仍应看到 `1.1.0`。最后一次明确发布才会提供 `1.2.0`。

演练要换站时，把 `--mirror` 的值换成提供同一套件、用同一公钥签名的可信站点地址。省略 `--mirror` 使用主站，脚本不会自动换站。看到 `x509: certificate signed by unknown authority` 时，先核对站点和证书链。如果所在网络需要已核准的私有根证书，在上面 `docker run` 之前加一行 `cp "$APPROVED_CA" "$keys/approved.crt"`。先把 `APPROVED_CA` 设为该证书的本地路径。[演练脚本](rehearse.sh)只在容器内导入证书。不要关闭证书校验，也不要把它提交到仓库。

## 脚本会改动什么

[customer-archive.sh](customer-archive.sh) 使用当前账号的 aptly 配置。`--help` 列出环境变量。使用独立的测试账号，先确认签名身份和发布目录。

| 子命令 | 结果 |
| --- | --- |
| `mirror` | 为每个上游组件创建 `CUSTOMER_DATE` 对应的快照。日期为八位数字，同一日期只能同步一次 |
| `add` | 把包加入自有仓库，等下一次发布 |
| `publish` | 创建自有包快照并签名发布。同日重发会给新快照加 `-2`、`-3` 等后缀。命令立即生效，没有 `--dry-run` |
| `rollback` | 只切换上游，保留已发布的自有包。待发布的包和设备上已装的版本保持原样 |

回退后把 `CUSTOMER_DATE` 改成已恢复的上游快照日期，再发布后续更新。脚本和手工示例的发行名、快照名不同，请为一个站点选定一种方式。需要设备降级时，按[应用回退](../docs/zh/system_integration/self_hosted_software_source.md#升级和回退)处理。
