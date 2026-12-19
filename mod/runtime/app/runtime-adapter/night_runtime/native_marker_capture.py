"""Append only the known common SpEffect apply entry to the existing capture."""
import argparse
import struct
import sys
from pathlib import Path
from .native_effect_profile import build as effect_build
from .protocol import ROOT,canonical


def build(image):
    blob,info=effect_build(image);header=list(struct.unpack_from('<8I',blob));header[1]=4;header[4]=12
    before=image.read(0x3c80a0,16);after=image.read(0x3c8a18,15)
    if before!=bytes.fromhex('48895c24105556574154415541564157') or after!=bytes.fromhex('488b9c24e80100004881c4a0010000'):
        raise ValueError('common apply frame changed')
    # R8 is the actor, EDX is the effect. The original source load is from
    # RBP+140; the original frame gives entry-RSP+68. No extra raw-stack ABI.
    anchors=[{'rva':rva,'bytes':image.read(rva,size).hex()} for rva,size in ((0x3c80bf,13),(0x3c882c,6),(0x3c8a97,4))]
    if anchors[1]['bytes']!='8b8540010000' or anchors[2]['bytes']!='895c2460':raise ValueError('common apply source argument changed')
    site=(12,0x3c80a0,16,0,0x3c8a18,15,0x1d8,0)
    blob=struct.pack('<8I',*header)+blob[32:]+struct.pack('<8I32s32s',*site,before,after)
    info.update(abi=4,sites=info['sites']+[dict(zip(('kind','entry_rva','entry_size','entry_rsp_bias','return_rva','return_size','return_stack_delta','mode'),site),entry_prefix=before.hex(),return_prefix=after.hex())],
        marker_capture_anchors=anchors,marker_entry={'rva':0x3c80a0,'effect_arg':1,'actor_arg':2,'source_entry_rsp_offset':0x68},
        note='common actual apply receipts, not proof that a pulse is an eligible enemy settlement')
    return blob,info


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--exe',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--header',type=Path)
    args=parser.parse_args();sys.path.insert(0,str(ROOT/'reinforcement-flow'));from inspect_native_item import Image
    blob,info=build(Image(args.exe));args.output.with_suffix('.bin').write_bytes(blob);args.output.with_suffix('.json').write_text(canonical(info),encoding='utf-8')
    if args.header:
        array=lambda raw:'{'+','.join('0x%02x'%value for value in raw)+'}'
        rows=[]
        for index in range(12):
            values=struct.unpack_from('<8I32s32s',blob,32+index*96)
            rows.append('{'+','.join('0x%x'%value for value in values[:8])+','+array(values[8])+','+array(values[9])+'}')
        anchors=['{0x%x,%d,%s}'%(anchor['rva'],len(bytes.fromhex(anchor['bytes'])),array(bytes.fromhex(anchor['bytes']))) for anchor in info['marker_capture_anchors']]
        args.header.write_text('/* Known common apply frame only; no kill semantics admission. */\nstatic const nr_marker_capture_profile expected_marker_capture_profile={'+','.join('0x%x'%value for value in struct.unpack_from('<8I',blob))+',{'+','.join(rows)+'}};\nstatic const struct {uint32_t rva,size;unsigned char bytes[32];} marker_capture_anchors[]={'+','.join(anchors)+'};\n',encoding='utf-8')
    print(canonical({'bytes':len(blob),'sites':12,'source_entry_rsp_offset':104,'kill_semantics_verified':False}))


if __name__=='__main__':main()
