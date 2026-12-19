"""Verify the fixed original executable paths used by the team reader."""
import argparse
import json
from pathlib import Path
import sys

ANCHORS = ((11526432, '488b4110488b4078c3'), (2167806, '488b0d435ea003e816cd8e00'), (14615664, '488b4178488b8980000000483bc17414488b124839501074114805f0000000483bc175efb8ffffffffc38b80d0000000c3'), (14616127, '488bf14438b21007000074464883c160488d542448'), (39312070, '488b09488bdae85f100000'), (39316314, '488b83b00c0000488906'), (1604846, '488b0dd3a1a9034883c4205be931aac600'), (14615706, '8b80d0000000c3'))

def build(image):
    for rva, expected in ANCHORS:
        if image.read(rva, len(bytes.fromhex(expected))).hex() != expected:
            raise ValueError('team_reader_original_path_changed:' + hex(rva))
    return dict(anchors=[dict(rva=rva, bytes=value) for rva,value in ANCHORS],
        network_global=0x3c21ec8, online_global=0x3c17248, record_stride=0xf0,
        evidence=['DF0470 maps record+10 key to record+D0 player index',
                  'DF0630 selects local connection via session+60 then 257DAC0/257EB30 reads connection+CB0',
                  '187CEE loads network global before DF2730',
                  '2113FE loads online global before AFE120 reads inner+78'],
        semantic_ready=False,
        unknown=['record keys versus Steam IDs under Redirector',
                 'session ID stability across expedition transitions and reconnect'])

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--image',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'reinforcement-flow'))
    from inspect_native_item import Image
    a.output.write_text(json.dumps(build(Image(a.image)),indent=2)+'\n',encoding='utf-8')

if __name__=='__main__':main()
