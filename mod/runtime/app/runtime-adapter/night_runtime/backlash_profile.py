"""C's five native vicinity listeners and five neutral lifetime markers."""
import argparse
import json
from pathlib import Path
import struct
NAMES=('poison_rot','bleed','frost','sleep','madness')
def build(resource):
    data=json.loads(Path(resource).read_text(encoding='utf-8-sig'));rows=[]
    for kind,start in (('listener',9600196),('marker',9600201)):
        for index,name in enumerate(NAMES):
            row=data['rows']['native.backlash.'+kind+'.'+name];raw=bytes.fromhex(row['row_hex'])
            if row['id']!=start+index or len(raw)!=1024:raise ValueError('native_backlash_resource_identity')
            rows.append(raw)
    blob=struct.pack('<8I',0x4e52424b,1,0x7c5d600,0x69e0dc2a,16,0,9600196,9600201)+b''.join(rows)
    return blob,dict(abi=1,bootstrap_abi=14,bytes=len(blob),observation_rpc=48,packet_bytes=192,
        listener_ids=list(range(9600196,9600201)),marker_ids=list(range(9600201,9600206)),C_resource=str(resource))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--resource',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    blob,info=build(a.resource);a.output.with_suffix('.bin').write_bytes(blob);a.output.with_suffix('.json').write_text(json.dumps(info,indent=2),encoding='utf-8');print(info)
