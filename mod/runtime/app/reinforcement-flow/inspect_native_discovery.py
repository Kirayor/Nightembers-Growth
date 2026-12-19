"""Bounded, read-only evidence for the native numerical discovery getter."""
import argparse
import json
import struct
from inspect_native_item import Image


def inspect(path):
    image = Image(path)
    regions = {
        'active_item_drop_rate_sum': (0x5071B0, 0x43),
        'integer_discovery_getter': (0x6C7E40, 0xE7),
        'ratio_discovery_getter': (0x6C7F30, 0xD6),
        'character_data_virtual_receiver': (0x66FA4E, 0x18),
        'character_cached_discovery': (0x66FFF9, 0x15),
        'status_builder_arguments': (0x82394C, 0x18),
        'status_builder_discovery': (0x823A72, 0x2D),
    }
    return {
        'executable': str(path),
        'scope': 'Static evidence only; no in-game numerical comparison performed.',
        'signature': 'int32 discovery(character_data, sp_effect_manager)',
        'receiver': 'character_data = ChrIns virtual slot 0x190(); sp_effect_manager = [ChrIns+0x190]',
        'parameter': 'SpEffectParam.itemDropRate at row offset 0x1F8; sum guarded by effect category 0x42',
        'constants': {hex(rva): struct.unpack('<f', image.read(rva, 4))[0]
                      for rva in (0x39A90CC, 0x32F369C, 0x32F36FC)},
        'regions': {name: [{'rva': hex(i.address), 'bytes': i.bytes.hex(),
                            'instruction': f'{i.mnemonic} {i.op_str}'}
                           for i in image.disassembler.disasm(image.read(rva, size), rva)]
                    for name, (rva, size) in regions.items()},
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('executable')
    args = parser.parse_args()
    print(json.dumps(inspect(args.executable), ensure_ascii=False, indent=2))
