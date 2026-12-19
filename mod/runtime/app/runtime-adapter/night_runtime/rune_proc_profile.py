"""C's owned on-attack listener and neutral zero-lifetime successor."""
import argparse
import json
from pathlib import Path
import struct


def build(resource):
    data=json.loads(Path(resource).read_text(encoding='utf-8-sig'));rows=[]
    for kind,ident in (('listener',9600206),('marker',9600207)):
        row=data['rows']['native.rune_proc.'+kind];raw=bytes.fromhex(row['row_hex'])
        if row['id']!=ident or len(raw)!=1024:raise ValueError('native_rune_proc_resource_identity')
        rows.append(raw)
    blob=struct.pack('<8I',0x4e525250,1,0x7c5d600,0x69e0dc2a,16,0,9600206,9600207)+b''.join(rows)
    return blob,dict(abi=1,bootstrap_abi=15,bytes=len(blob),observation_rpc=49,packet_bytes=3264,
        listener_id=9600206,marker_id=9600207,C_resource=str(resource),probability_owner='gameplay-core')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--resource',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    blob,info=build(a.resource);a.output.with_suffix('.bin').write_bytes(blob)
    a.output.with_suffix('.json').write_text(json.dumps(info,indent=2),encoding='utf-8');print(info)
