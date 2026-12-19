"""Bounded disk-only inspection of the actual player damage dispatch paths."""
import argparse
import struct
import sys
from pathlib import Path

from .protocol import ROOT,canonical


def inspect_candidates(image):
    vtable=0x2c11d00
    locator=struct.unpack('<Q',image.read(vtable-8,8))[0]-image.base
    type_rva=struct.unpack_from('<I',image.read(locator,24),12)[0]
    name=image.read(type_rva+16,64).split(b'\0',1)[0].decode('ascii')
    if name!='.?AVCSPlayerDamageModule@CS@@':raise ValueError('player_damage_vtable_type_changed')
    slots={i:struct.unpack('<Q',image.read(vtable+i*8,8))[0]-image.base for i in (7,8,9,13)}
    if slots!={7:0x440fb0,8:0x4314a0,9:0x4314d0,13:0x4411f0}:raise ValueError('player_damage_dispatch_changed')
    entries=sorted(set(slots.values())|{0x436530,0x437010,0x43be60,0x431810,0x431900,0x42c120,0x3d4180})
    flows={hex(entry):image.flow(entry,2500) for entry in entries}
    if any(flow['truncated'] or flow['unresolved'] for flow in flows.values()):raise ValueError('damage_candidate_flow_incomplete')
    return {'status':'static-candidates-only','callable':False,'verified_semantics':False,
            'class':name,'vtable_rva':vtable,'slots':slots,
            'candidates':[
                {'entry_rva':0x440fb0,'role':'actual player damage virtual dispatch',
                 'evidence':'slot 7 tests incoming R8+0x161 bit 1; tail-jumps to 0x436530 or 0x437010 with original RCX/RDX/R8',
                 'missing':'packet classification and successful melee-parry branch are not established'},
                {'entry_rva':0x437010,'role':'common damage resolution path',
                 'evidence':'reachable from player slot 7; tests packet +0x2B8 and +0x2C1/+0x2C2; calls 0x431810/0x431900 and shared 0x436530',
                 'missing':'no proven mapping from those booleans/bits to shield melee parry; source skill/held-item identity missing'},
                {'entry_rva':0x43be60,'role':'shared damage processing reached by virtual slots 8 and 9',
                 'evidence':'slot 8 gates on R8+0x2C3 bit 0; slot 9 also forwards packet +0x280 to 0x43CED0',
                 'missing':'result meaning, raw packet offsets and source weapon/skill association need observation'}],
            'excluded_as_success_receipts':[
                {'entry_rva':0x42c120,'reason':'only returns module this+8; pointer accessor'},
                {'entry_rva':0x3d4180,'reason':'only compares an actor pointer against singleton+0x174E8; actor/locality test, not collision success'},
                {'entry_rva':0x4411f0,'reason':'slot 13 selects equipment and returns parameter byte+0xDC bit 6; parameter eligibility alone is not damage resolution'},
                {'reason':'skill activation, guard/guard-counter states, executor actions and magic reflection cannot establish melee parry success'}],
            'event':'parry.resolved remains unavailable; no new game hook or verified flag',
            'flow_caveat':'Direct branches followed, calls retained as edges; this is not a complete transitive call graph.',
            'flows':flows}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();sys.path.insert(0,str(ROOT/'reinforcement-flow'))
    from inspect_native_item import Image
    result=inspect_candidates(Image(args.exe));args.output.write_text(canonical(result),encoding='utf-8')
    print(canonical({'status':result['status'],'candidates':[hex(c['entry_rva']) for c in result['candidates']],'output':str(args.output)}))


if __name__=='__main__':main()
