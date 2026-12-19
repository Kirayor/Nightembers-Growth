"""Pin actual state305 accumulation, native interval/lifetime and category selectors."""
import argparse
import json
from pathlib import Path
import re
import sys

def build(image):
    entries=(0x510b20,0x510b70,0x510bd0,0x511450,0x508e20,0x50db90,0x50da20,0x50dbb0,0x50e570,0x50e240,
             0xea0830,0xea1960,0x511700,0x511b80,0x511d20)
    code={};constants={};flows={}
    for entry in entries:
        f=image.flow(entry,1800)
        if f['truncated']or f['unresolved']:raise ValueError('combo native flow incomplete:'+hex(entry))
        flows[hex(entry)]=f
        for x in f['instructions']:
            rva=int(x['rva'],16);ins=next(image.disassembler.disasm(image.read(rva,15),rva));raw=image.read(rva,ins.size)
            code.update((rva+n,v)for n,v in enumerate(raw))
            if 'rip' in ins.op_str:
                match=re.search(r'\[rip ([+-]) (0x[0-9a-f]+)\]',ins.op_str)
                if match and ins.mnemonic!='lea':
                    target=rva+ins.size+int(match[2],16)*(1 if match[1]=='+'else-1)
                    constants[target]=image.read(target,16).hex()
    parts=[];addresses=sorted(code);start=previous=addresses[0];chunk=bytearray([code[start]])
    for address in addresses[1:]:
        if address!=previous+1 or len(chunk)==32:parts.append(dict(rva=start,bytes=chunk.hex()));start=address;chunk=bytearray()
        chunk.append(code[address]);previous=address
    parts.append(dict(rva=start,bytes=chunk.hex()))
    return dict(entries=[hex(v)for v in entries],parts=parts,constants=[dict(rva=k,bytes=v)for k,v in constants.items()],
        flows=flows,category_scope='actual 510BD0/511450 selectors: 120 has no category-match branch; state305 not a forced unique-state selector; exact ID refresh remains',
        lookup_entry_prefix=image.read(0xea17e0,26).hex(),lookup_return=image.read(0xea1939,27).hex())

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--exe',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--header',type=Path,required=True);a=p.parse_args()
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'reinforcement-flow'));from inspect_native_item import Image
    d=build(Image(a.exe));a.output.write_text(json.dumps(d,indent=2),encoding='utf-8')
    entries=['{0x%x,%d,{%s}}'%(v['rva'],len(bytes.fromhex(v['bytes'])),','.join(str(n)for n in bytes.fromhex(v['bytes'])))for v in d['parts']]
    a.header.write_text('/* Local EXE state305/expiry/category witnesses; no game action or stage assertion. */\nstatic const struct {uint32_t rva,size;unsigned char bytes[64];} combo_route_anchors[]={'+','.join(entries)+'};\n',encoding='utf-8')
    print(dict(parts=len(d['parts']),constants=len(d['constants'])))
