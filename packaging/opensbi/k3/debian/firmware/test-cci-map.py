#!/usr/bin/env python3
"""Run the real K3 early-init caller and map with hardware access stubbed."""
import argparse
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--source-root', type=Path,
                    default=Path(__file__).resolve().parents[2])
root = parser.parse_args().source_root.resolve()
source = (root / 'platform/generic/spacemit/spacemit_k3.c').read_text()
start = source.index('static int spacemit_k3_early_init(')
# Nested blocks are indented; the first column-zero brace closes the caller.
end = source.index('\n}', start) + 2
caller = source[start:end]
cluster_macro = re.search(r'^#define CPU_TO_CLUSTER\(cpu\).*$', source, re.M).group(0)

fixture = r'''
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <spacemit/k3/k3.h>

#define array_size(a) (sizeof(a) / sizeof((a)[0]))
#define current_hartid() 0U
#define SBI_DOMAIN_MEMREGION_ENF_PERMISSIONS 1UL
#define SBI_DOMAIN_MEMREGION_M_RWX 7UL
#define PAGE_SIZE 4096UL
PLAT_CCI_MAP;
struct fdt_match { int unused; };
struct sbi_scratch { unsigned long warmboot_addr; };
static uint32_t hartids[PLATFORM_CLUSTER_COUNT * PLATFORM_MAX_CPUS_PER_CLUSTER];
static struct sbi_scratch scratch[array_size(hartids)];
static struct {
    unsigned int hart_count;
    uint32_t *hart_index2id;
} platform = { array_size(hartids), hartids };
static const int *registered_map;
static unsigned int registered_count, calls, seen;

static void fail(const char *reason, unsigned int index)
{
    fprintf(stderr, "K3 CCI map: %s index=%u count=%u\n",
            reason, index, registered_count);
    exit(2);
}
static void cci_init(uintptr_t base, const int *map, unsigned int count)
{
    if (base != PLATFORM_CCI_ADDR || count != PLATFORM_CLUSTER_COUNT)
        fail("invalid platform map", count);
    registered_map = map;
    registered_count = count;
}
static void cci_enable_snoop_dvm_reqs(unsigned int index)
{
    int port;
    /* Check the actual caller's index before dereferencing the real map. */
    if (index >= registered_count)
        fail("out-of-map call", index);
    port = registered_map[index];
    if (port < 0 || port >= 7 || (seen & (1U << port)))
        fail("invalid or duplicate hardware port", index);
    seen |= 1U << port;
    calls++;
}
static struct sbi_scratch *sbi_hartid_to_scratch(unsigned int hart)
{
    if (hart >= array_size(scratch))
        fail("invalid hart", hart);
    return &scratch[hart];
}
static void writel(uint32_t value, void *address)
{
    (void)value;
    (void)address;
}
static void spacemit_devote_pwrdown_cluster(unsigned int hart)
{
    (void)hart;
}
static void _start_warm_dummy(unsigned long arg)
{
    (void)arg;
}
static int sbi_domain_root_add_memrange(unsigned long start, unsigned long size,
                                      unsigned long align, unsigned long flags)
{
    (void)start;
    (void)size;
    (void)align;
    (void)flags;
    return 0;
}
'''
main = r'''
int main(void)
{
    unsigned int expected = 0;
    for (unsigned int i = 0; i < array_size(hartids); i++) {
        hartids[i] = i;
        scratch[i].warmboot_addr = 0x1000;
    }
    for (unsigned int i = 0; i < array_size(cci_map); i++)
        expected |= 1U << cci_map[i];
    if (spacemit_k3_early_init(true, NULL, NULL) ||
        calls != array_size(cci_map) || seen != expected)
        fail("caller did not enable exactly the declared map", calls);
    printf("K3 CCI map: passed (%u valid calls, ports=0x%x)\n", calls, seen);
    return 0;
}
'''
with tempfile.TemporaryDirectory(prefix='k3-cci-map-') as directory:
    harness = Path(directory) / 'caller.c'
    binary = Path(directory) / 'caller'
    harness.write_text(fixture + '\n' + cluster_macro + '\n' + caller + '\n' + main)
    command = shlex.split(os.environ.get('BUILD_CC', 'cc')) + [
        '-std=gnu11', '-O2', '-Wall', '-Werror',
        '-I' + str(root / 'platform/generic/include'),
        str(harness), '-o', str(binary),
    ]
    subprocess.run(command, check=True, timeout=30)
    result = subprocess.run([str(binary)], timeout=5)
    raise SystemExit(result.returncode)
