"""Disk-only witnesses for native seven-ailment observation and accumulation."""
import argparse
import json
from pathlib import Path
import sys

def build(image):
    code={}
    for entry in (0x508e20,0x509790,0x510fd0,0xea19c0,0x42cd70):
        flow=image.flow(entry,1600)
        if flow['truncated'] or flow['unresolved']:raise ValueError('incomplete ailment function')
        for row in flow['instructions']:
            rva=int(row['rva'],16);ins=next(image.disassembler.disasm(image.read(rva,15),rva))
            code.update((rva+i,b) for i,b in enumerate(image.read(rva,ins.size)))
    # Caller supplies the same verified resist module and the converted integer.
    for rva,size in ((0x3db4cf,29),(0x42d7eb,20),(0x3c8885,32),(0x3c8a10,8),(0x3c8a16,2)):
        code.update((rva+i,b) for i,b in enumerate(image.read(rva,size)))
    ranges=[]
    for address,value in sorted(code.items()):
        if ranges and address==ranges[-1][0]+len(ranges[-1][1]) and len(ranges[-1][1])<64:ranges[-1][1].append(value)
        else:ranges.append([address,bytearray([value])])
    return {'ailment_order':['poison','rot','bleed','curse','frost','sleep','madness'],
        'module_vtable':0x2c113c8,'threshold_offset':0x2c,'remaining_offset':0x10,'triggers_offset':0x64,
        'active_query':0x508e20,'immunity_query':0x509790,'accumulate':0x42cd70,
        'healing_flask_notification':7010299,'burst_ms':200,
        'parts':[{'rva':r,'bytes':b.hex()} for r,b in ranges],
        'scope':'original integer accumulation including native trigger scheduling; no live gameplay acceptance'}

def main():
    p=argparse.ArgumentParser();p.add_argument('--exe',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--header',type=Path,required=True)
    a=p.parse_args();sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'reinforcement-flow'))
    from inspect_native_item import Image
    info=build(Image(a.exe));a.output.write_text(json.dumps(info,indent=2),encoding='utf-8')
    rows=['{0x%x,%d,{%s}}'%(v['rva'],len(bytes.fromhex(v['bytes'])),','.join('0x%02x'%b for b in bytes.fromhex(v['bytes'])))for v in info['parts']]
    a.header.write_text('/* Generated from the local pinned EXE, never a downloaded RVA assumption. */\nstatic const struct {uint32_t rva,size;unsigned char bytes[64];} flask_anchors[]={'+','.join(rows)+'};\n',encoding='utf-8')
    print(json.dumps({'parts':len(rows),'accumulate':hex(info['accumulate'])}))

if __name__=='__main__':main()
