"""Explicit effect application/lookup/HP and physical consumers, disk only."""
import argparse
import struct
import sys
from pathlib import Path
from .native_lifecycle_profile import build as lifecycle_build
from .protocol import ROOT,canonical

EXTRA=((8,0x3c8a40,19,0,0x3c8aec,16,0xe8,0),
       (9,0xea17e0,15,0,0xea1939,15,0x38,0),
       (10,0x50c1b0,15,0,0x50c21c,15,0x48,0),
       (11,0x510750,14,0,0x51075d,1,0,2))


def build(image):
    blob,info=lifecycle_build(image);header=list(struct.unpack_from('<8I',blob));header[1]=3;header[4]=11
    blob=struct.pack('<8I',*header)+blob[32:];extra=[]
    for values in EXTRA:
        _,entry,n,_,ret,m,_,_=values;before=image.read(entry,n);after=image.read(ret,m)
        for pc,raw in ((entry,before),(ret,after)) if not values[-1] else ():
            ins=list(image.disassembler.disasm(raw,pc))
            if sum(i.size for i in ins)!=len(raw) or any(i.mnemonic.startswith(('j','call','ret')) or 'rip' in i.op_str for i in ins):
                raise ValueError('effect_site_requires_relocation')
        if values[-1]==2 and (before!=bytes.fromhex('488b014885c07406f30f104038c3') or after!=b'\xc3' or image.read(0x51075e,4)!=bytes.fromhex('0f57c0c3')):
            raise ValueError('physical_leaf_control_flow_changed')
        extra.append(dict(zip(('kind','entry_rva','entry_size','entry_rsp_bias','return_rva','return_size','return_stack_delta','mode'),values),entry_prefix=before.hex(),return_prefix=after.hex()))
        blob+=struct.pack('<8I32s32s',*values,before,after)
    anchors=[{'rva':rva,'bytes':image.read(rva,n).hex()} for rva,n in ((0xea1846,7),(0xea192e,11),(0x5056e6,7),(0x51075e,4),
        (0x510310,32),(0x510356,20),(0x50c1e4,34),(0x428c88,20),(0x503128,8),
        (0x3146e0,9),(0x30b294,20),(0x426de0,27))]
    info.update(abi=3,sites=info['sites']+extra,effect_anchors=anchors,
                effect_sources={'actor_apply':0x3c8a40,'parameter_lookup':0xea17e0,'parameter_table':15,'hp_aggregate':0x50c1b0,'physical_node_consumer':0x510750},
                note='passive actual actor/source/parameter results; no host admission or gameplay success follows from capture')
    return blob,info


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--exe',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--header',type=Path)
    args=p.parse_args();sys.path.insert(0,str(ROOT/'reinforcement-flow'));from inspect_native_item import Image
    blob,info=build(Image(args.exe));args.output.with_suffix('.bin').write_bytes(blob);args.output.with_suffix('.json').write_text(canonical(info),encoding='utf-8')
    if args.header:
        array=lambda raw:'{'+','.join('0x%02x'%v for v in raw)+'}'
        rows=[]
        for i in range(11):
            values=struct.unpack_from('<8I32s32s',blob,32+i*96);rows.append('{'+','.join('0x%x'%v for v in values[:8])+','+array(values[8])+','+array(values[9])+'}')
        anchors=['{0x%x,%d,%s}'%(a['rva'],len(bytes.fromhex(a['bytes'])),array(bytes.fromhex(a['bytes']))) for a in info['effect_anchors']]
        args.header.write_text('/* Pinned optional effect trace; never an admission profile. */\nstatic const nr_effect_profile expected_effect_profile={'+','.join('0x%x'%v for v in struct.unpack_from('<8I',blob))+',{'+','.join(rows)+'}};\nstatic const struct {uint32_t rva,size;unsigned char bytes[64];} effect_anchors[]={'+','.join(anchors)+'};\n',encoding='utf-8')
    print(canonical({'bytes':len(blob),'sites':11,'output':str(args.output)}))


if __name__=='__main__':main()
