"""Local EXE condition OR, native cycle self-apply/source16 and lifetime bodies."""
import argparse
import json
from pathlib import Path
import re
import sys
from .combo_route import build as combo_build
def build(image):
    base=combo_build(image);entries=(0x50f740,0x511da0,0x510fe0,0xea1aa0,0x50af26,0x3c7fd0,0x50ee20)
    code={};constants={p['rva']:p for p in base['constants']};flows=base['flows']
    for p in base['parts']:code.update((p['rva']+n,v)for n,v in enumerate(bytes.fromhex(p['bytes'])))
    for entry in entries:
        f=image.flow(entry,2500)
        if f['truncated']or f['unresolved']:raise ValueError('native_backlash_flow_incomplete:'+hex(entry))
        flows[hex(entry)]=f
        for x in f['instructions']:
            rva=int(x['rva'],16);ins=next(image.disassembler.disasm(image.read(rva,15),rva));code.update((rva+n,v)for n,v in enumerate(image.read(rva,ins.size)))
            m=re.search(r'\[rip ([+-]) (0x[0-9a-f]+)\]',ins.op_str)
            if m and ins.mnemonic!='lea':
                at=rva+ins.size+int(m[2],16)*(1 if m[1]=='+'else-1);constants[at]=dict(rva=at,bytes=image.read(at,16).hex())
    parts=[]
    for at,value in sorted(code.items()):
        if parts and at==parts[-1][0]+len(parts[-1][1])and len(parts[-1][1])<32:parts[-1][1].append(value)
        else:parts.append([at,bytearray([value])])
    return dict(base,entries=base['entries']+[hex(v)for v in entries],parts=[dict(rva=r,bytes=b.hex())for r,b in parts],constants=list(constants.values()),flows=flows,
        cycle='actual50AF26 reads row+128 only when native node flags permit; calls3C7FD0; original helper calls existing common-apply3C80A0 with self/self/source16; return caller3C8082')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--exe',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--header',type=Path,required=True);a=p.parse_args()
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'reinforcement-flow'));from inspect_native_item import Image
    d=build(Image(a.exe));a.output.write_text(json.dumps(d,indent=2),encoding='utf-8')
    rows=['{0x%x,%d,{%s}}'%(p['rva'],len(bytes.fromhex(p['bytes'])),','.join(str(v)for v in bytes.fromhex(p['bytes'])))for p in d['parts']]
    a.header.write_text('/* Original condition, cycle and lifetime bodies; unchanged 18 capture sites. */\nstatic const struct {uint32_t rva,size;unsigned char bytes[64];} backlash_route_anchors[]={'+','.join(rows)+'};\n',encoding='utf-8');print(dict(parts=len(rows)))
