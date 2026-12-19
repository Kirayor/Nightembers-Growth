"""Exact C neutral state305 listeners and outputs; no project growth values."""
import argparse
import json
from pathlib import Path
import struct

def build(resource):
    d=json.loads(Path(resource).read_text(encoding='utf-8-sig'));rows=d['rows'];ordered=[]
    for kind,start in (('listener',9600190),('marker',9600193)):
        for n in range(1,4):
            row=rows['native.combo.'+kind+'.'+str(n)]
            if row['id']!=start+n-1:raise ValueError('combo IDs differ from coordinator allocation')
            raw=bytes.fromhex(row['row_hex'])
            if len(raw)!=1024:raise ValueError('combo row size')
            ordered.append(raw)
    blob=struct.pack('<8I',0x4e52434f,1,0x7c5d600,0x69e0dc2a,16,0,9600190,9600193)+b''.join(ordered)
    return blob,dict(abi=1,bootstrap_abi=13,bytes=len(blob),C_resource=str(resource),listener_ids=[9600190,9600191,9600192],marker_ids=[9600193,9600194,9600195])

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--resource',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    blob,info=build(a.resource);a.output.with_suffix('.bin').write_bytes(blob);a.output.with_suffix('.json').write_text(json.dumps(info,indent=2),encoding='utf-8');print(info)
