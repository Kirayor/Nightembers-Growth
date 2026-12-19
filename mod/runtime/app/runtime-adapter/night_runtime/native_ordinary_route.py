"""Pin the existing item-cache builder and its actual passive/hit getters."""
import argparse
import json
from pathlib import Path
import struct
import sys


def build(image):
    # The obfuscated body has explicit absolute-return selectors into 2F28/2F50.
    # Include both branches, rather than stopping at their computed ret.
    entries=(0x6a2e10,0x6a2f28,0x6a2f50,0xe6e150,0xe6e430,0xe6e3b0,0xe6e3f0,0xe6e890,0xe6e8a0,
        0x512660,0x512e90,0x512880,0x6a2010,0x6a2370,0x512990,0x512860,
        0x5056d0,0x504e80,0x3d3a10)
    code={};relocations=[]
    for entry in entries:
        flow=image.flow(entry,2400)
        if flow['truncated'] or flow['unresolved']:raise ValueError('incomplete cache routing body')
        for record in flow['instructions']:
            rva=int(record['rva'],16);instruction=next(image.disassembler.disasm(image.read(rva,15),rva))
            raw=image.read(rva,instruction.size);code.update((rva+i,value) for i,value in enumerate(raw))
            if instruction.mnemonic=='movabs':
                value=int(instruction.op_str.split(',')[-1],0)
                if 0x140000000<=value<0x147c5d600:
                    packed=struct.pack('<Q',value);offset=raw.find(packed)
                    if offset<0:raise ValueError('absolute target encoding')
                    relocations.append({'rva':rva+offset,'target':value-0x140000000})
    code.update((0x32f3b30+i,value) for i,value in enumerate(image.read(0x32f3b30,16)))
    dispatcher=image.read(0x50ebd0,17)
    decoded=list(image.disassembler.disasm(dispatcher,0x50ebd0))
    if [(i.mnemonic,i.op_str) for i in decoded]!=[('test','edx, edx'),('js','0x50ebe0'),('mov','rcx, qword ptr [rcx + 8]'),('mov','r8d, r9d'),('jmp','0x3c8a40'),('ret','')]:raise ValueError('native dispatcher ABI drift')
    code.update((0x50ebd0+i,value) for i,value in enumerate(dispatcher))
    ranges=[]
    for address,value in sorted(code.items()):
        if ranges and address==ranges[-1][0]+len(ranges[-1][1]) and len(ranges[-1][1])<64:ranges[-1][1].append(value)
        else:ranges.append([address,bytearray([value])])
    return {'cache_builder':0x6a2e10,'attachment_table':185,'passive_offset':12,'hit_offset':0,'passive_condition_flag_offset':32,
        'controller_apply':0x512660,'controller_remove':0x512e90,'player_remove_query':0x3d3a10,'source_remove':0x5056d0,
        'vtable_methods':{str(offset):struct.unpack('<Q',image.read(0x2c1b7c8+offset,8))[0]-image.base for offset in (0x30,0x38,0x60,0x68,0x70)},
        'parts':[{'rva':rva,'bytes':raw.hex()} for rva,raw in ranges],
        'fixture_relocations':list({value['rva']:value for value in relocations}.values()),
        'scope':'exact engine item cache and native condition bits; actual activation and final combat remain separate'}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--exe',type=Path,required=True);p.add_argument('--header',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'reinforcement-flow'));from inspect_native_item import Image
    result=build(Image(args.exe));args.output.write_text(json.dumps(result,indent=2),encoding='utf-8')
    rows=[]
    for part in result['parts']:
        raw=bytes.fromhex(part['bytes']);rows.append('{0x%x,%d,{%s}}'%(part['rva'],len(raw),','.join(str(v) for v in raw)))
    relocations=['{0x%x,0x%x}'%(value['rva'],value['target']) for value in result['fixture_relocations']]
    args.header.write_text('/* Existing 6A2E10 cache routing, both computed-return branches and actual attachment getters. */\nstatic const struct {uint32_t rva,size;unsigned char bytes[64];} native_ordinary_route_anchors[]={'+','.join(rows)+'};\nstatic const struct {uint32_t rva,target;} native_ordinary_route_relocations[]={'+','.join(relocations)+'};\n',encoding='utf-8')
    print(json.dumps({'anchors':len(rows),'fixture_absolute_relocations':len(result['fixture_relocations'])}))


if __name__=='__main__':main()
