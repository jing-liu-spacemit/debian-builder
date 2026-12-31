/* SPDX-License-Identifier: BSD-2-Clause */
#include <sbi/sbi_error.h>
#include "../../platform/generic/spacemit/k3_boot_identity.c"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static const char *cached_info;
static unsigned int cache_reads;

int sbi_printf(const char *format, ...)
{
	(void)format;
	return 0;
}

void *sbi_memcpy(void *dest, const void *src, size_t count)
{
	return memcpy(dest, src, count);
}

int sbi_memcmp(const void *left, const void *right, size_t count)
{
	return memcmp(left, right, count);
}

int rpmi_shmem_cached_platform_info(unsigned int id, char *buffer,
				   unsigned int capacity, unsigned int *length)
{
	(void)id;
	cache_reads++;
	*length = 0;
	if (!cached_info)
		return SBI_ENOENT;
	assert(strlen(cached_info) < capacity);
	*length = strlen(cached_info);
	memcpy(buffer, cached_info, *length + 1);
	return 0;
}

static void make_tree(void *fdt, int slots, int controllers)
{
	int chosen, node, i, index;
	fdt32_t reg[20];
	char zeros[41] = {0};
	char name[32];
	assert(!fdt_create_empty_tree(fdt, 4096));
	assert(!fdt_setprop_u32(fdt, 0, "#address-cells", 2));
	assert(!fdt_setprop_u32(fdt, 0, "#size-cells", 2));
	chosen = fdt_add_subnode(fdt, 0, "chosen");
	assert(chosen >= 0);
	if (slots) {
		assert(!fdt_setprop(fdt, chosen, "spacemit,opensbi-build-id", zeros, 41));
		assert(!fdt_setprop_u32(fdt, chosen, "spacemit,opensbi-version", 0));
		assert(!fdt_setprop(fdt, chosen, "spacemit,esos-rcpu0-build-id", zeros, 22));
		assert(!fdt_setprop_u32(fdt, chosen, "spacemit,esos-rcpu0-version", 0));
	}
	for (i = 0; i < 4; i++) {
		reg[4 * i] = cpu_to_fdt32(1);
		reg[4 * i + 1] = cpu_to_fdt32(0xe00000 + i * 0x1000);
		reg[4 * i + 2] = 0;
		reg[4 * i + 3] = cpu_to_fdt32(0x1000);
	}
	reg[16] = 0;
	reg[17] = cpu_to_fdt32(0xcac90c00);
	reg[18] = 0;
	reg[19] = cpu_to_fdt32(0x100);
	for (index = 0; index < controllers; index++) {
		snprintf(name, sizeof(name), "mailbox%d", index);
		node = fdt_add_subnode(fdt, 0, name);
		assert(node >= 0);
		assert(!fdt_setprop_string(fdt, node, "compatible", "riscv,rpmi-shmem-mbox"));
		assert(!fdt_setprop(fdt, node, "reg", reg, sizeof(reg)));
	}
	assert(!fdt_pack(fdt));
	cache_reads = 0;
}

static unsigned int version(const void *fdt, const char *name)
{
	int length, chosen = fdt_path_offset(fdt, "/chosen");
	const fdt32_t *value = fdt_getprop(fdt, chosen, name, &length);
	assert(value && length == 4);
	return fdt32_to_cpu(*value);
}

static void run_handoff(void *fdt)
{
	unsigned int size = fdt_totalsize(fdt);
	unsigned char guard[64];
	memset((char *)fdt + size, 0xa5, sizeof(guard));
	memset(guard, 0xa5, sizeof(guard));
	spacemit_boot_identity_capture(fdt);
	assert(!spacemit_boot_identity_fixup(fdt, NULL));
	assert(fdt_totalsize(fdt) == size);
	assert(!memcmp((char *)fdt + size, guard, sizeof(guard)));
}

int main(void)
{
	unsigned char fdt[4096 + 64];
	int chosen, length;
	const char *id;
	cached_info = "os0_rcpu:012345abcdef;version=5";
	make_tree(fdt, 1, 1);
	run_handoff(fdt);
	assert(cache_reads == 1);
	assert(version(fdt, "spacemit,opensbi-version") == 10);
	assert(version(fdt, "spacemit,esos-rcpu0-version") == 5);
	chosen = fdt_path_offset(fdt, "/chosen");
	id = fdt_getprop(fdt, chosen, "spacemit,opensbi-build-id", &length);
	assert(length == 41 && !strcmp(id, OPENSBI_VERSION_GIT));
	id = fdt_getprop(fdt, chosen, "spacemit,esos-rcpu0-build-id", &length);
	assert(length == 22 && !strcmp(id, "os0_rcpu:012345abcdef"));

	/* No cached response cannot trigger retries or inherit the last boot. */
	cached_info = NULL;
	make_tree(fdt, 1, 1);
	run_handoff(fdt);
	assert(cache_reads == 1);
	assert(version(fdt, "spacemit,opensbi-version") == 10);
	assert(version(fdt, "spacemit,esos-rcpu0-version") == 0);

	cached_info = "os0_rcpu:012345abcdef;version=05";
	make_tree(fdt, 1, 1);
	run_handoff(fdt);
	assert(version(fdt, "spacemit,esos-rcpu0-version") == 0);

	/* An ambiguous controller must not be queried or selected by position. */
	cached_info = "os0_rcpu:012345abcdef;version=5";
	make_tree(fdt, 1, 2);
	run_handoff(fdt);
	assert(cache_reads == 0);
	assert(version(fdt, "spacemit,esos-rcpu0-version") == 0);

	/* Old and incorrectly sized DTBs stay unchanged instead of growing. */
	make_tree(fdt, 0, 1);
	run_handoff(fdt);
	chosen = fdt_path_offset(fdt, "/chosen");
	assert(!fdt_getprop(fdt, chosen, "spacemit,opensbi-version", &length));
	make_tree(fdt, 1, 1);
	chosen = fdt_path_offset(fdt, "/chosen");
	assert(!fdt_setprop(fdt, chosen, "spacemit,opensbi-version", "\0", 1));
	assert(!fdt_pack(fdt));
	run_handoff(fdt);
	chosen = fdt_path_offset(fdt, "/chosen");
	assert(fdt_getprop(fdt, chosen, "spacemit,opensbi-version", &length) && length == 1);
	puts("K3 boot identity handoff: passed (host test; no controller access)");
	return 0;
}
