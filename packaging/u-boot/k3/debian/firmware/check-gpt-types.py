#!/usr/bin/python3
"""Compile the actual JSON parser on the build host and check OS/NOR behavior.

Only board access is stubbed. The parser, size conversion, UUID validation and
cJSON implementation come from the current source tree. No device is opened.
"""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def function(text, name):
    match = re.search(r'^int ' + re.escape(name) + r'\([^\n]*\)\n\{.*?^\}', text, re.M | re.S)
    if not match:
        raise ValueError('missing parser function: ' + name)
    return match[0]


HEADER = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdbool.h>
#include <stdint.h>
#include <ctype.h>
#include <errno.h>
#include "cJSON.h"
typedef uint32_t u32;
typedef unsigned long ulong;
#define UUID_STR_LEN 36
#define IS_ENABLED(option) GUID_SUPPORT
#define FLASH_IMG_FOLDER ""
#define RESULT_FAIL -1
#define BOOT_MODE_NOR 1
#define BOOT_MODE_NAND 2
#define pr_err(...) do {} while (0)
#define pr_info(...) do {} while (0)
#define pr_debug(...) do {} while (0)
#define simple_strtoul strtoul
struct flash_volume_image { char *name, *file_name; };
struct part_info_fixture {
 bool hidden;
 struct flash_volume_image *volume_images;
 int volume_images_count;
 unsigned long part_offset, part_size;
 char *part_name, *size, *file_name;
};
struct flash_dev {
 struct part_info_fixture parts_info[32];
 struct { bool fastboot_flash_gpt; char *gpt_table; } gptinfo;
 char *mtd_table;
};
static u32 boot_mode;
static int offset_updates;
static ulong opensbi_offset, esos_offset, uboot_offset;
static u32 get_boot_pin_select(void) { return boot_mode; }
static int env_set_hex(const char *name, ulong value) {
 offset_updates++;
 if (!strcmp(name,"opensbi_offset")) opensbi_offset=value;
 if (!strcmp(name,"esos_offset")) esos_offset=value;
 if (!strcmp(name,"uboot_offset")) uboot_offset=value;
 return 0;
}
static int env_set(const char *name, const char *value) { return 0; }
'''

MAIN = r'''
int main(int argc, char **argv) {
 struct flash_dev device = {0};
 if (argc != 3) return 64;
 boot_mode = atoi(argv[2]);
 int result = _parse_flash_config(&device, argv[1]);
 printf("{\"result\":%d,\"gpt\":\"%s\",\"mtd\":\"%s\",\"offset_updates\":%d,\"opensbi_offset\":%lu,\"esos_offset\":%lu,\"uboot_offset\":%lu}\n",
        result, device.gptinfo.gpt_table ? device.gptinfo.gpt_table : "",
        device.mtd_table ? device.mtd_table : "", offset_updates, opensbi_offset, esos_offset, uboot_offset);
 return 0;
}
'''


def check(root):
    parser = root / 'drivers/fastboot/fb_spacemit.c'
    uuid = root / 'lib/uuid.c'
    cjson = root / 'lib/cJSON.c'
    source = parser.read_text()
    code = HEADER + '\n' + function(uuid.read_text(), 'uuid_str_valid') + '\n'
    code += function(source, 'transfer_string_to_ul') + '\n'
    code += function(source, '_parse_flash_config') + '\n' + MAIN
    esp = 'C12A7328-F81F-11D2-BA4B-00A0C93EC93B'
    linux = '0fc63daf-8483-4772-8e79-3d69d8477de4'
    def document(fmt='gpt', **kwargs):
        return {'format': fmt, 'partitions': [dict(name='rootfs', size='64K', **kwargs)]}
    vectors = [
        (1, document(type=esp, offset='1M'), 3, 0, 'name=rootfs,start=1M,size=64K,type=' + esp + ';', None, 0),
        (1, document(type=linux), 3, 0, 'name=rootfs,size=64K,type=' + linux + ';', None, 0),
        (1, document(), 3, 0, 'name=rootfs,size=64K;', None, 0),
        (1, document(type='invalid'), 3, -22, None, None, 0),
        (1, document(type=True), 3, -22, None, None, 0),
        (0, document(type=esp), 3, -22, None, None, 0),
        (0, document(), 3, 0, 'name=rootfs,size=64K;', None, 0),
        (1, document(fmt='mtd', type='invalid'), 1, 0, None, '64K@0K(rootfs)', 0),
        (1, document(type='invalid', hidden=True), 3, 0, '', None, 0),
    ]
    for fmt, mode, updates in [('gpt', 1, 0), ('gpt', 3, 1), ('mtd', 1, 1), ('mtd', 3, 0)]:
        doc = {'format': fmt, 'partitions': [{'name': 'opensbi', 'offset': '1M', 'size': '64K'}]}
        vectors.append((1, doc, mode, 0, None, None, updates))
    fixture = root / 'debian/firmware/tests/partition_nor.json'
    nor = json.loads(fixture.read_bytes())
    expected_table = ('128K@0K(bootinfo),512K@128K(fsbl),64K@640K(env),1M@704K(esos),'
                      '384K@1728K(opensbi),4M@2112K(uboot)')
    # Exact current NOR layout, with and without pre-existing type fields.
    for enabled in (0, 1):
        for typed in (False, True):
            doc = copy.deepcopy(nor)
            if typed:
                for part in doc['partitions']:
                    part['type'] = 'mtd-existing-type'
            vectors.append((enabled, doc, 1, 0, None, expected_table, 3))
    vectors.append((1, nor, 2, 0, None, expected_table, 3))
    vectors.append((1, nor, 3, 0, None, expected_table, 0))
    with tempfile.TemporaryDirectory(prefix='uboot-gpt-parser-') as temporary:
        directory = Path(temporary)
        include = directory / 'include'
        (include / 'linux').mkdir(parents=True)
        (include / 'linux/kernel.h').write_text('')
        (include / 'common.h').write_text('#include <limits.h>\n')
        (include / 'cJSON.h').write_bytes((root / 'include/cJSON.h').read_bytes())
        (directory / 'parser.c').write_text(code)
        programs = {}
        for enabled in (0, 1):
            program = directory / ('parser-' + str(enabled))
            compiled = subprocess.run([os.environ.get('HOSTCC', 'cc'), '-std=gnu11', '-O0',
                            '-DGUID_SUPPORT=' + str(enabled), '-I' + str(include),
                            str(directory / 'parser.c'), str(cjson), '-o', str(program)],
                           capture_output=True, text=True, timeout=120)
            if compiled.returncode:
                raise ValueError('host JSON parser compilation failed: ' + compiled.stderr[-4000:])
            programs[enabled] = program
        for index, (enabled, doc, mode, status, gpt, mtd, updates) in enumerate(vectors):
            run = subprocess.run([str(programs[enabled]), json.dumps(doc), str(mode)],
                                 check=True, capture_output=True, text=True, timeout=10)
            result = json.loads(run.stdout.splitlines()[-1])
            if result['result'] != status or result['offset_updates'] != updates \
                    or gpt is not None and result['gpt'] != gpt or mtd is not None and result['mtd'] != mtd:
                raise ValueError('JSON GPT/NOR parser regression at vector ' + str(index) + ': ' + repr(result))
            if doc == nor or len(doc['partitions']) == len(nor['partitions']):
                expected = {'opensbi_offset': 1728 * 1024, 'esos_offset': 704 * 1024,
                            'uboot_offset': 2112 * 1024} if mode in (1, 2) else dict.fromkeys(
                                ['opensbi_offset', 'esos_offset', 'uboot_offset'], 0)
                if any(result[name] != value for name, value in expected.items()):
                    raise ValueError('NOR environment offsets changed at vector ' + str(index))
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    return {'scope': 'compiled_k3_json_gpt_parser_regression', 'passed': True, 'cases': len(vectors),
            'source_sha256': digest(parser), 'uuid_sha256': digest(uuid), 'cjson_sha256': digest(cjson),
            'nor_partition_fixture_sha256': digest(fixture),
            'hardware_tested': False}


if __name__ == '__main__':
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[2])
    args = arguments.parse_args()
    print(json.dumps(check(args.root), sort_keys=True))
