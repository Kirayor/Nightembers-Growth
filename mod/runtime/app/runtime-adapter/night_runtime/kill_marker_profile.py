"""Serialize C's allocated neutral trigger rows for the ABI5 observation host."""
import json
import struct
from pathlib import Path


def build(path):
    data=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if data.get('schema')!=1:raise ValueError('C marker resource schema required')
    listener,pulse=data['listener'],data['pulse'];ids=[listener['id'],pulse['id']]
    if any(type(value) is not int or not 0<value<2**31 for value in ids) or ids[0]==ids[1]:raise ValueError('two distinct allocated SpEffect IDs required')
    rows=[bytes.fromhex(entry['row_hex']) for entry in (listener,pulse)]
    for index,row in enumerate(rows):
        if len(row)!=1024:raise ValueError('marker resource row must be 1024 bytes')
        for offset in (16,20,24,56,60,64,68,476):
            if struct.unpack_from('<I',row,offset)[0]!=0x3f800000:raise ValueError('marker stat must be neutral')
        for offset in (260,292,296,300):
            if struct.unpack_from('<i',row,offset)[0]!=-1:raise ValueError('marker extra trigger or output chain')
        if struct.unpack_from('<i',row,780)[0]!=(ids[1] if index==0 else -1):raise ValueError('marker trigger target mismatch')
        duration=struct.unpack_from('<f',row,8)[0]
        if not (duration==-1 if index==0 else 0<duration<=.1):raise ValueError('marker lifetime mismatch')
    binary=struct.pack('<4I4i',0x4e524b4d,1,0x7c5d600,0x69e0dc2a,*ids,16,0)+b''.join(rows)
    return binary,{'abi':1,'bootstrap_abi':5,'listener':ids[0],'pulse':ids[1],
        'resource_source':str(Path(path).resolve()),'row_bytes':1024,'profile_bytes':2080,
        'semantic_ready':False,'kill_credit_source':'candidate-observation-only',
        'required_live_semantic':'the owned trigger is observed once per eligible enemy settlement and never for non-kill rewards; current facts do not establish this relationship',
        'capture':'actual common apply kind22 entry/return plus event-time six slots, both hands, native creation/version and owner',
        'not_counted':['getter invocation','PARAM lookup','node scan','rune balance delta','synthetic kill']}
