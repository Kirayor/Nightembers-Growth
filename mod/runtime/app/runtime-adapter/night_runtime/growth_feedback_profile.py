"""C's exact neutral one-shot row -> ABI6 local host policy."""
import json
from pathlib import Path
import struct


def build(resource,*,marker_resource,registry,physical=(9600037,9600038,9600039)):
    data=json.loads(Path(resource).read_text(encoding='utf-8-sig'))
    ids=json.loads(Path(registry).read_text(encoding='utf-8-sig'))
    if data.get('schema')!=1:raise ValueError('C feedback resource schema required')
    entry=data['feedback'];ident=entry['id'];row=bytes.fromhex(entry['row_hex'])
    if ident!=ids['native.feedback.positive03.growth'] or ident!=9600189:raise ValueError('registered C feedback ID required')
    baseline=bytes.fromhex(json.loads(Path(marker_resource).read_text(encoding='utf-8-sig'))['pulse']['row_hex'])
    if len(row)!=1024 or len(baseline)!=1024:raise ValueError('feedback row size')
    expected=bytearray(baseline);struct.pack_into('<f',expected,8,.1);struct.pack_into('<i',expected,368,350300)
    if row!=expected:raise ValueError('feedback row must differ from reviewed neutral pulse only in lifetime/VFX')
    binary=struct.pack('<4I5i3I',0x4e524746,1,0x7c5d600,0x69e0dc2a,ident,16,*physical,0,0,0)+row
    return binary,{'abi':1,'bootstrap_abi':6,'pulse':ident,'vfx':350300,'duration':.1,'profile_bytes':len(binary),
        'resource_source':str(Path(resource).resolve()),'physical':list(physical),'request_rpc':35,'poll_rpc':36,
        'meaning':'at-most-once phase invocation after changed applied positive:3; rendered VFX still needs live acceptance'}
