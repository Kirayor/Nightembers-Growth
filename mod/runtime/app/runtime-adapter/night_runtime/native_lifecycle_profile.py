"""Fixed lifecycle extension of the existing five-site capture; disk only."""
import argparse
import struct
import sys
from pathlib import Path
from .native_lineage_profile import build as lineage_build,SITES
from .protocol import ROOT,canonical

EXTRA=((6,0xc27870,16,0,0xc27cea,16,0x88,0),
       (7,0x1fed40,16,0,0x1ff9c5,16,0x278,0))


def build(image):
    base,info=lineage_build(image);header=list(struct.unpack_from('<8I',base));header[1]=2;header[4]=7
    blob=struct.pack('<8I',*header)+base[32:];sites=[]
    for values in EXTRA:
        _,entry,n,_,ret,m,_,_=values;before=image.read(entry,n);after=image.read(ret,m)
        for pc,raw in ((entry,before),(ret,after)):
            ins=list(image.disassembler.disasm(raw,pc))
            if sum(i.size for i in ins)!=len(raw) or any(i.mnemonic.startswith(('j','call','ret')) or 'rip' in i.op_str for i in ins):
                raise ValueError('lifecycle_site_requires_relocation')
        sites.append(dict(zip(('kind','entry_rva','entry_size','entry_rsp_bias','return_rva','return_size','return_stack_delta','mode'),values),entry_prefix=before.hex(),return_prefix=after.hex()))
        blob+=struct.pack('<8I32s32s',*values,before,after)
    anchors=[{'rva':pc,'bytes':image.read(pc,n).hex()} for pc,n in ((0xc27919,24),(0xc27969,46),(0xc2792f,38),(0x202160,27),(0x1ff9b3,18),(0x6b2558,5))]
    info.update(abi=2,sites=info['sites']+sites,lifecycle_anchors=anchors,
        lifecycle_sources={'mode_accept':0xc27870,'load_accepted':0x1fed40,'load_caller_return':0x6b255d},
        note='actual mode-reset acceptance and successful game-data load; same-mode map changes are not starts; continuation still requires journal/checkpoint continuity')
    return blob,info


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--exe',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--header',type=Path)
    args=p.parse_args();sys.path.insert(0,str(ROOT/'reinforcement-flow'));from inspect_native_item import Image
    blob,info=build(Image(args.exe));args.output.with_suffix('.bin').write_bytes(blob);args.output.with_suffix('.json').write_text(canonical(info),encoding='utf-8')
    if args.header:
        array=lambda b:'{'+','.join('0x%02x'%v for v in b)+'}'
        rows=[]
        for n in range(7):
            v=struct.unpack_from('<8I32s32s',blob,32+n*96);rows.append('{'+','.join('0x%x'%x for x in v[:8])+','+array(v[8])+','+array(v[9])+'}')
        anchors=['{0x%x,%d,%s}'%(a['rva'],len(bytes.fromhex(a['bytes'])),array(bytes.fromhex(a['bytes']))) for a in info['lifecycle_anchors']]
        args.header.write_text('/* Pinned executable; additional fixed lifecycle sites. */\nstatic const nr_lifecycle_profile expected_lifecycle_profile={'+','.join('0x%x'%x for x in struct.unpack_from('<8I',blob))+',{'+','.join(rows)+'}};\nstatic const struct {uint32_t rva,size;unsigned char bytes[64];} lifecycle_anchors[]={'+','.join(anchors)+'};\n',encoding='utf-8')
    print(canonical({'bytes':len(blob),'sites':7,'output':str(args.output)}))


if __name__=='__main__':main()
