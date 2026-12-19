"""Append the existing read-only parry site to the normal growth host."""
import argparse
import json
from pathlib import Path
import struct
import sys


def build(image):
    from .native_rescue_capture import build_combined
    from .native_parry_capture import build as parry_build
    base, info = build_combined(image)
    parry, detail = parry_build(image)
    header = list(struct.unpack_from('<8I', base))
    header[1] = 9
    header[4] = 20
    row = bytearray(parry[32:])
    struct.pack_into('<I', row, 0, 20)
    info.update(abi=9, site_count=20, parry=detail,
                sites=info['sites'] + [dict(kind=20, entry_rva=detail['site'][1], return_rva=detail['site'][4])],
                note='Growth, transfer, revival and passive parry observations on one host; parry is not a growth event')
    return struct.pack('<8I', *header) + base[32:] + row, info


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exe', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--header', type=Path, required=True)
    a = p.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'reinforcement-flow'))
    from inspect_native_item import Image
    blob, info = build(Image(a.exe))
    a.output.with_suffix('.bin').write_bytes(blob)
    a.output.with_suffix('.json').write_text(json.dumps(info, indent=2), encoding='utf-8')
    array = lambda b: '{' + ','.join(hex(v) for v in b) + '}'
    rows = []
    for i in range(20):
        row = struct.unpack_from('<8I32s32s', blob, 32 + i * 96)
        rows.append('{' + ','.join(hex(v) for v in row[:8]) + ',' + array(row[8]) + ',' + array(row[9]) + '}')
    a.header.write_text('/* Normal growth plus passive parry. */\nstatic const nr_full_capture_profile expected_full_capture_profile={' + ','.join(hex(v) for v in struct.unpack_from('<8I', blob)) + ',{' + ','.join(rows) + '}};\n', encoding='utf-8')


if __name__ == '__main__':
    main()
