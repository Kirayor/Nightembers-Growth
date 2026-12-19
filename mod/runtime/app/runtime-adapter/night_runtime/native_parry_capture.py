"""Pinned original parry-attempt frame, discovered from MoreBuff's hook target.

This captures acceptance and both actors; it does not assert shield provenance.
"""
import json
from pathlib import Path
import struct

SITE=(1,0x4367f0,21,0,0x436e34,15,0x158,0)
ANCHORS=((0x436819,11),(0x436c47,14),(0x438125,21),
         (0x43f1ac,23),(0x43f204,26),(0x43f4c5,21),
         (0x66f210,7),(0x66c2d0,15),(0x66f9c0,17),(0x66b8c0,15),(0x66b8ef,18),
         (0x43f155,28),(0x43f1eb,25),(0x43f26e,7),
         (0x40d608,15),(0x6a20cb,9),(0x9e90d6,10),(0xe4d75f,8))


def build(image):
    from .native_transfer_capture import build as transfer_build
    base,_=transfer_build(image)
    header=list(struct.unpack_from('<8I',base));header[1]=7;header[4]=1
    entry=image.read(SITE[1],SITE[2]);end=image.read(SITE[4],SITE[5])
    for address,raw in ((SITE[1],entry),(SITE[4],end)):
        instructions=list(image.disassembler.disasm(raw,address))
        if sum(x.size for x in instructions)!=len(raw) or any('rip' in x.op_str or x.mnemonic=='call' for x in instructions):
            raise ValueError('Parry capture frame changed')
    if entry.hex()!='4c8bdc55535641564157498d6ba84881ec30010000' or end.hex()!='4881c430010000415f415e5e5b5dc3':
        raise ValueError('Unexpected parry frame')
    anchors=[dict(rva=a,bytes=image.read(a,n).hex()) for a,n in ANCHORS]
    info=dict(site=list(SITE),entry_prefix=entry.hex(),return_prefix=end.hex(),anchors=anchors,
        observation_only=True,canonical_events=False,shield_source_verified=False,
        count_policy='each successful shield parry; full enemy stagger is not required')
    return struct.pack('<8I',*header)+struct.pack('<8I32s32s',*SITE,entry,end),info


def generate(image,output,header):
    blob,info=build(image)
    output=Path(output);output.with_suffix('.bin').write_bytes(blob)
    output.with_suffix('.json').write_text(json.dumps(info,indent=2),encoding='utf-8')
    values=struct.unpack_from('<8I32s32s',blob,32)
    array=lambda b:'{'+','.join(hex(v) for v in b)+'}'
    site='{'+','.join(hex(v) for v in values[:8])+','+array(values[8])+','+array(values[9])+'}'
    guards=','.join('{'+hex(x['rva'])+','+str(len(bytes.fromhex(x['bytes'])))+','+array(bytes.fromhex(x['bytes']))+'}' for x in info['anchors'])
    Path(header).write_text('/* Original parry acceptance; observation only. */\nstatic const nr_parry_capture_profile expected_parry_capture_profile={'+','.join(hex(v) for v in struct.unpack_from('<8I',blob))+',{'+site+'}};\nstatic const struct {uint32_t rva,size;unsigned char bytes[32];} parry_capture_anchors[]={'+guards+'};\n',encoding='utf-8')
