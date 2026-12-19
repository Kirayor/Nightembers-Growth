"""Pin one read-only Player near-death updater on the local executable."""
import argparse
import json
from pathlib import Path
import struct
import sys

def build(image):
    from .native_marker_capture import build as marker_build
    old,_=marker_build(image);header=list(struct.unpack_from('<8I',old));header[1]=6;header[4]=1
    site=(1,0x674eb0,14,0,0x67544b,17,0xd8,0)
    entry=image.read(site[1],site[2]);ret=image.read(site[4],site[5])
    for address,raw in ((site[1],entry),(site[4],ret)):
        instructions=list(image.disassembler.disasm(raw,address))
        if sum(i.size for i in instructions)!=len(raw)or any('rip'in i.op_str or i.mnemonic=='call'for i in instructions):raise ValueError('rescue probe relocation changed')
    anchors=[dict(rva=rva,bytes=image.read(rva,size).hex())for rva,size in ((0x675149,43),(0x66f5a4,84),(0x675201,36),(0x66f5d4,39),(0x66f61a,59))]
    info=dict(abi=6,site_count=1,record_kind=29,entry_rva=site[1],entry_prefix=entry.hex(),return_rva=site[4],return_prefix=ret.hex(),
        image_size=header[2],pe_timestamp=header[3],anchors=anchors,
        fixture_frame=image.read(0x674ebe,24).hex(),fixture_return_tail=image.read(0x67545c,21).hex(),
        observation='Player +710 native state before/after updater; 1->2 is revival-start candidate, not a canonical rescue completion',
        stable_account_mapping=False,team_authority=False,completion_semantics_verified=False)
    return struct.pack('<8I',*header)+struct.pack('<8I32s32s',*site,entry,ret),info

def build_combined(image):
    from .native_transfer_capture import build as transfer_build
    old,info=transfer_build(image);rescue,detail=build(image)
    header=list(struct.unpack_from('<8I',old));header[1]=8;header[4]=19
    row=bytearray(rescue[32:]);struct.pack_into('<I',row,0,19)
    info.update(abi=8,site_count=19,rescue=detail,
        sites=info['sites']+[dict(kind=19,entry_rva=detail['entry_rva'],return_rva=detail['return_rva'])],
        note='Original 18 growth/item/effect sites plus native revival observation; no revival gameplay qualification')
    return struct.pack('<8I',*header)+old[32:]+bytes(row),info


def main():
    p=argparse.ArgumentParser();p.add_argument('--exe',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--header',type=Path,required=True)
    p.add_argument('--combined',action='store_true',help='append revival to the normal 18-site host')
    a=p.parse_args();sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'reinforcement-flow'))
    from inspect_native_item import Image
    blob,info=(build_combined if a.combined else build)(Image(a.exe));a.output.with_suffix('.bin').write_bytes(blob);a.output.with_suffix('.json').write_text(json.dumps(info,indent=2),encoding='utf-8')
    array=lambda raw:'{'+','.join('0x%02x'%b for b in raw)+'}'
    if a.combined:
        rows=[]
        for i in range(19):
            row=struct.unpack_from('<8I32s32s',blob,32+i*96)
            rows.append('{'+','.join('0x%x'%v for v in row[:8])+','+array(row[8])+','+array(row[9])+'}')
        a.header.write_text('/* Growth host plus pinned revival observation. */\nstatic const nr_growth_rescue_capture_profile expected_growth_rescue_capture_profile={'+','.join('0x%x'%v for v in struct.unpack_from('<8I',blob))+',{'+','.join(rows)+'}};\n',encoding='utf-8')
        print(json.dumps({'bytes':len(blob),'sites':19,'revival_gameplay_ready':False}));return
    row=struct.unpack_from('<8I32s32s',blob,32)
    site='{'+','.join('0x%x'%v for v in row[:8])+','+array(row[8])+','+array(row[9])+'}'
    anchors=['{0x%x,%d,%s}'%(v['rva'],len(bytes.fromhex(v['bytes'])),array(bytes.fromhex(v['bytes'])))for v in info['anchors']]
    a.header.write_text('/* Pinned read-only near-death updater, no gameplay authority. */\nstatic const nr_rescue_capture_profile expected_rescue_capture_profile={'+','.join('0x%x'%v for v in struct.unpack_from('<8I',blob))+',{'+site+'}};\nstatic const struct {uint32_t rva,size;unsigned char bytes[128];} rescue_capture_anchors[]={'+','.join(anchors)+'};\n',encoding='utf-8')
    print(json.dumps({'bytes':len(blob),'sites':1,'record_kind':29,'completion_ready':False}))

if __name__=='__main__':main()
