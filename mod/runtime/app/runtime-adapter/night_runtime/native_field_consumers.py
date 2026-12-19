"""Disk-only pinned pure leaf getters for known SpEffect node fields."""
import argparse
import json
from pathlib import Path
import struct
import sys


FORMATS={'f':1,'i':2,'I':3,'h':4,'H':5,'b':6,'B':7}
KNOWN={56:0x510750,60:0x5102e0,64:0x50ffd0,68:0x510a40,476:0x50ff50}


def build(image,mapping):
    getters=[];missing=[]
    for name,field in sorted(mapping['fields'].items()):
        offset=field['offset'];fmt=field['format'];matches=[]
        if fmt not in FORMATS:missing.append(name);continue
        short=offset<128;displacement=bytes([offset]) if short else struct.pack('<I',offset)
        modrm=b'\x40' if short else b'\x80'
        opcode={'f':b'\xf3\x0f\x10','i':b'\x8b','I':b'\x8b','h':b'\x0f\xbf','H':b'\x0f\xb7','b':b'\x0f\xbe','B':b'\x0f\xb6'}[fmt]
        load=opcode+modrm+displacement
        zero=b'\x0f\x57\xc0' if fmt=='f' else b'\x33\xc0'
        code=b'\x48\x8b\x01\x48\x85\xc0\x74'+bytes([len(load)+1])+load+b'\xc3'+zero+b'\xc3'
        for section in image.sections:
            if not section['executable']:continue
            raw=image.data[section['raw']:section['raw']+section['rawsize']];position=0
            while True:
                at=raw.find(code,position)
                if at<0:break
                rva=section['rva']+at
                # Same pinned effect-getter cluster; never arbitrary calls.
                if 0x500000<=rva<0x520000:matches.append(rva)
                position=at+1
        if not matches:missing.append(name);continue
        selected=KNOWN.get(offset,min(matches))
        if selected not in matches:raise ValueError('known consumer body drift: '+name)
        getters.append({'name':name,'offset':offset,'format':fmt,'native_format':FORMATS[fmt],
            'rva':selected,'code_hex':code.hex(),'matches':matches,'proof':'exact pure node->row leaf; not a gameplay/condition acceptance'})
    return {'image_size':0x7c5d600,'pe_timestamp':0x69e0dc2a,'getters':getters,'missing':missing}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--exe',type=Path,required=True);p.add_argument('--map',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--header',type=Path)
    args=p.parse_args();sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'reinforcement-flow'))
    from inspect_native_item import Image
    result=build(Image(args.exe),json.loads(args.map.read_text(encoding='utf-8-sig')))
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    if args.header:
        lines=[]
        for entry in result['getters']:
            raw=bytes.fromhex(entry['code_hex']);array='{'+','.join(str(x) for x in raw)+'}'
            lines.append('{%d,%d,0x%x,%d,%s}'%(entry['offset'],entry['native_format'],entry['rva'],len(raw),array))
        args.header.write_text('/* Pinned pure field getters; disk evidence, no live acceptance. */\nstatic const struct {uint32_t offset,format,rva,size;unsigned char code[32];} field_consumers[]={'+','.join(lines)+'};\n',encoding='utf-8')
    print(json.dumps({'getters':len(result['getters']),'missing':result['missing']}))


if __name__=='__main__':main()
