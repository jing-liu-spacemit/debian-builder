[简体中文](README.md)

# Try the repository tool locally

For server setup, publication and device updates, see [Host your own repository](../docs/en/system_integration/self_hosted_software_source.md). Try the workflow in a disposable container without a server, board or production key. Acme is a fictional manufacturer.

## Rehearse publication and rollback

Run Bash at the builder root with Docker, `base64`, `sha256sum`, the `debian:13` image and network access. [Check the public key digest](../docs/en/image.md#verify-downloads). The following commands decode and verify the key from the builder and mount it read-only at `/in`.

This rehearsal reads a signed index from a second archive. It downloads only K3 kernel metapackages and skips the kernel itself, dependencies and sources. The archive can lag behind the primary site. The rehearsal leaves device repositories unchanged.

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

Look for `REHEARSAL_OK` on the last line. The rehearsal signs and publishes inside the container with a temporary key. The message `Verified customer package` confirms that the client downloaded an exact copy of the replacement metapackage from your repository. The test client sees `acme-config 1.0.0`, then `1.1.0`. Staging `1.2.0` and restoring the old upstream snapshot should leave the client on `1.1.0`. Only the final publication should make `1.2.0` available.

To rehearse against a different archive, supply a trusted address for the same suite signed by the same key. Omitting `--mirror` selects the primary archive. The script never switches automatically. If you see `x509: certificate signed by unknown authority`, check the site and certificate chain. If your network requires an approved private root certificate, set `APPROVED_CA` to its local path and insert `cp "$APPROVED_CA" "$keys/approved.crt"` before `docker run`. The [rehearsal script](rehearse.sh) imports it only in the container. Keep certificate verification enabled and the certificate out of the repository.

## What the script changes

[customer-archive.sh](customer-archive.sh) uses the current account's aptly configuration. See `--help` for environment variables. Use a dedicated test account and confirm the signing identity and publication directory first.

| Command | Result |
| --- | --- |
| `mirror` | Creates an upstream snapshot for each component on `CUSTOMER_DATE`. Use an eight-digit date and mirror only once per date |
| `add` | Stages packages in your repository for the next publication |
| `publish` | Takes a snapshot of your packages, signs and publishes immediately. Further snapshots on that date get suffixes such as `-2` and `-3`. There is no `--dry-run` |
| `rollback` | Switches upstream snapshots while keeping your published packages. Staged packages and installed versions stay unchanged |

After rollback, set `CUSTOMER_DATE` to the restored upstream date before publishing again. Choose one method for each site because the manual example and script use different distribution and snapshot names. To downgrade a device, see [rolling back an application](../docs/en/system_integration/self_hosted_software_source.md#upgrade-and-roll-back).
