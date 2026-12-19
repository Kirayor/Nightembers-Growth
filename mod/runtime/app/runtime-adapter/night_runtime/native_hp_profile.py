"""Pin the complete HP refresh entry and the proven weapon-slot source path."""
import argparse
import json
import struct
import sys
from pathlib import Path
from .protocol import ROOT,canonical


def build(image):
    anchors=[]
    def add(rva,size):anchors.append({'rva':rva,'bytes':image.read(rva,size).hex()})
    # Resolve chained unwind records to the callable entry, never a fragment.
    entry=0x428c43;chain=[]
    while True:
        start,end,unwind=next(v for v in image.functions if v[0]==entry)
        head=image.read(unwind,4);flags=head[0]>>3;chain.append(start)
        if not flags&4:break
        entry=struct.unpack('<III',image.read(unwind+4+((head[2]+1)//2)*4,12))[0]
    if entry!=0x428bf0:raise ValueError('hp_refresh_entry_changed')
    add(entry,0x428f05-entry)
    for rva,size in ((0x42c120,5),(0x42c130,12),(0x426d40,7),(0x426d50,7),(0x426d60,7),
                     (0x3dae28,17),(0x3db3d2,17),(0x67107e,17)):
        add(rva,size)
    consumers=[]
    for entry in (0x50c230,0x50c2a0):
        flow=image.flow(entry,180)
        targets=[int(x['operands'],16) for x in flow['instructions'] if x['mnemonic']=='call' and x['operands'].startswith('0x51')]
        if len(targets)!=1:raise ValueError('resource_consumer_changed')
        consumers.append(targets[0])
        for start in (entry,targets[0]):
            code=image.flow(start,180)
            finish=max(int(x['rva'],16)+next(image.disassembler.disasm(image.read(int(x['rva'],16),15),int(x['rva'],16),count=1)).size for x in code['instructions'])
            if code['unresolved'] or code['truncated'] or not 0<finish-start<=1024:raise ValueError('resource_consumer_extent_unknown')
            add(start,finish-start)
    sources=[]
    for rva,size in ((0x2c1b7a8,24),(0x51269f,15),(0x5126f8,20),(0x50ebd0,17),
                     (0x3c882c,10),(0x3db444,24),(0x50a580,35),(0x50d2d4,9),(0x50d4d4,9),(0x5056e6,18)):
        sources.append({'rva':rva,'bytes':image.read(rva,size).hex()})
    methods=[struct.unpack('<Q',image.read(0x2c10b88+i*8,8))[0]-image.base for i in range(5)]
    return {'abi':1,'refresh_entry':0x428bf0,'module_vtable':0x2c10b88,'module_methods':methods,'controller_source_method':0x50ebd0,'unwind_chain':chain,
            'resource_node_getters':consumers,'refresh_anchors':anchors,'source_anchors':sources,
            'weapon_slot_sources':list(struct.unpack('<6i',image.read(0x2c1b7a8,24))),
            'weapon_apply_return':0x51270b,'generic_source_observed_in_code':16,
            'mode':'explicit clamp-only DL=0; never registered by bootstrap; actual admission and source selection remain independent'}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--exe',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--header',type=Path)
    a=p.parse_args();sys.path.insert(0,str(ROOT/'reinforcement-flow'));from inspect_native_item import Image
    info=build(Image(a.exe));a.output.write_text(canonical(info),encoding='utf-8')
    if a.header:
        array=lambda rows:'{'+','.join('{0x%x,%d,{%s}}'%(x['rva'],len(bytes.fromhex(x['bytes'])),','.join('0x%02x'%v for v in bytes.fromhex(x['bytes']))) for x in rows)+'}'
        a.header.write_text('/* Disk-pinned callable HP entry and slot-source path; no admission. */\n'+
            'static const struct {uint32_t rva,size;unsigned char bytes[1024];} hp_refresh_anchors[]='+array(info['refresh_anchors'])+';\n'+
            'static const uint32_t hp_module_methods[5]={'+','.join('0x%x'%v for v in info['module_methods'])+'};\n'+
            'static const struct {uint32_t rva,size;unsigned char bytes[64];} source_slot_anchors[]='+array(info['source_anchors'])+';\n',encoding='utf-8')
    print(canonical({'output':str(a.output),'entry':hex(info['refresh_entry']),'resource_node_getters':[hex(x) for x in info['resource_node_getters']],'slot_sources':info['weapon_slot_sources']}))


if __name__=='__main__':main()
