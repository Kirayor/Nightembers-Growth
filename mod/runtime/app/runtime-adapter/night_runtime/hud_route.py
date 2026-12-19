"""Pin native icon admission and its four icon sources from the local EXE."""
import argparse
import json
from pathlib import Path
import sys

def build(image):
    parts=[]
    for start,size in ((0x7deb30,0x45),(0x511ac0,0x35),(0xea0bc8,0x40)):
        raw=image.read(start,size)
        for offset in range(0,size,64):parts.append({'rva':start+offset,'bytes':raw[offset:offset+64].hex()})
    if image.read(0x511ac0,5)!=bytes.fromhex('f30f10434c'):raise ValueError('native icon timer source changed')
    return {'collector':0x7deb30,'node_remaining_time':0x4c,'icon_offsets':[0,0x118,0x254,0x1d8],
        'permanent_display_offset':0x353,'permanent_display_mask':8,'encoded_offset':0x3c5,'encoded_mask':64,'parts':parts,
        'fixture_collector_bytes':image.read(0x7deb30,0x2d4).hex()}

def main():
    p=argparse.ArgumentParser();p.add_argument('--exe',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--header',type=Path,required=True)
    a=p.parse_args();sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'reinforcement-flow'))
    from inspect_native_item import Image
    info=build(Image(a.exe));a.output.write_text(json.dumps(info,indent=2),encoding='utf-8')
    rows=['{0x%x,%d,{%s}}'%(v['rva'],len(bytes.fromhex(v['bytes'])),','.join('0x%02x'%b for b in bytes.fromhex(v['bytes'])))for v in info['parts']]
    a.header.write_text('/* Local native collector admission, timer and four icon sources. */\nstatic const struct {uint32_t rva,size;unsigned char bytes[64];} hud_anchors[]={'+','.join(rows)+'};\n',encoding='utf-8')
    print(json.dumps({'parts':len(rows)}))

if __name__=='__main__':main()
