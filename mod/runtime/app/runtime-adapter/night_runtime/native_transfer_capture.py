"""Append the pinned native drop/UID/pickup chain to the paired capture."""
import argparse
import json
from pathlib import Path
import struct
import sys
from .native_marker_capture import build as marker_build

SITES=(
    (13,0x7e91a0,18,0,0x7e9264,16,0xa8,4),
    (14,0x6c16f0,14,0,0x6c1911,16,0xa8,0),
    (15,0x570410,15,0,0x570410,15,0,3),
    (16,0x5759e0,16,0,0x5759e0,16,0,3),
    (17,0x57ca60,18,0,0x57cdb8,15,0x128,0),
    (18,0x57b490,15,0,0x57b52b,14,0x48,0),
)

def build(image):
    blob,info=marker_build(image);header=list(struct.unpack_from('<8I',blob));header[1]=5;header[4]=18;rows=[]
    for values in SITES:
        kind,entry,size,bias,ret,ret_size,delta,mode=values
        before=image.read(entry,size);after=image.read(ret,ret_size)
        for address,raw in ((entry,before),(ret,after)):
            instructions=list(image.disassembler.disasm(raw,address))
            if sum(i.size for i in instructions)!=len(raw):raise ValueError('transfer probe splits instruction')
            if mode!=4 and any('rip' in i.op_str or i.mnemonic=='call'for i in instructions):raise ValueError('unexpected transfer relocation')
        rows.append(struct.pack('<8I32s32s',*values,before,after))
    drop=image.read(0x7e91ab,7)
    if drop[:3]!=bytes.fromhex('488b05')or image.read(0x7e926f,1)!=b'\xe8':raise ValueError('drop cookie relocation changed')
    cookie=0x7e91b2+struct.unpack_from('<i',drop,3)[0]
    anchors=[{'rva':rva,'bytes':image.read(rva,size).hex()}for rva,size in ((0x574fa8,13),(0x5789ce,0x62),(0x57b4e7,15),(0x57a33f,5),(0x57a6af,5))]
    info.update(abi=5,site_count=18,sites=info['sites']+[dict(zip(('kind','entry_rva','entry_size','entry_rsp_bias','return_rva','return_size','return_stack_delta','mode'),v),entry_prefix=image.read(v[1],v[2]).hex(),return_prefix=image.read(v[4],v[5]).hex())for v in SITES],
        transfer_capture_anchors=anchors,drop_cookie_rva=cookie,entry_only_kinds=[25,26],
        note='native UID correlation; entry-only dispatch is not a consumed drop or accepted pickup receipt')
    copied=[]
    for ins in image.flow(0x570410,1000)['instructions']:
        rva=int(ins['rva'],16);decoded=next(image.disassembler.disasm(image.read(rva,15),rva));copied.append({'rva':rva,'bytes':image.read(rva,decoded.size).hex()})
    info['fixture_descriptor_copy_parts']=copied
    return struct.pack('<8I',*header)+blob[32:]+b''.join(rows),info

def main():
    p=argparse.ArgumentParser();p.add_argument('--exe',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--header',type=Path,required=True)
    a=p.parse_args();sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'reinforcement-flow'))
    from inspect_native_item import Image
    blob,info=build(Image(a.exe));a.output.with_suffix('.bin').write_bytes(blob);a.output.with_suffix('.json').write_text(json.dumps(info,indent=2),encoding='utf-8')
    array=lambda raw:'{'+','.join('0x%02x'%b for b in raw)+'}'
    rows=[]
    for i in range(18):
        row=struct.unpack_from('<8I32s32s',blob,32+i*96);rows.append('{'+','.join('0x%x'%v for v in row[:8])+','+array(row[8])+','+array(row[9])+'}')
    anchors=['{0x%x,%d,%s}'%(v['rva'],len(bytes.fromhex(v['bytes'])),array(bytes.fromhex(v['bytes'])))for v in info['transfer_capture_anchors']]
    a.header.write_text('/* Local drop serializer/UID/pickup frames. */\nstatic const nr_transfer_capture_profile expected_transfer_capture_profile={'+','.join('0x%x'%v for v in struct.unpack_from('<8I',blob))+',{'+','.join(rows)+'}};\nstatic const struct {uint32_t rva,size;unsigned char bytes[128];} transfer_capture_anchors[]={'+','.join(anchors)+'};\n#define NR_DROP_COOKIE_RVA 0x%x\n'%info['drop_cookie_rva'],encoding='utf-8')
    print(json.dumps({'bytes':len(blob),'sites':18,'drop_cookie_rva':hex(info['drop_cookie_rva'])}))

if __name__=='__main__':main()
