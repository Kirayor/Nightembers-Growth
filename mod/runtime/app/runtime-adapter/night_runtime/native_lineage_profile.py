"""Build the fixed, default-off pickup/upgrade lineage capture profile from disk."""
import argparse
import struct
import sys
from pathlib import Path
from .protocol import ROOT,canonical

SITES=(
    (1,0x1f0160,16,0,0x1f05de,16,0xb8,0),
    (2,0x6a04f0,16,0,0x6a0696,16,0x88,0),
    (3,0x6c5354a,17,24,0x6a0893,14,0x78,0),
    (4,0x69f080,17,0,0x69f542,17,0xe8,0),
    (5,0x1f107c4,14,0,0x19fb1fa,1,0,1),
)

def build(image):
    # Use the same PE fields as the native route preparation.
    pe=struct.unpack_from('<I',image.data,0x3c)[0]
    size=struct.unpack_from('<I',image.data,pe+24+56)[0]
    timestamp=struct.unpack_from('<I',image.data,pe+8)[0]
    header=(0x4e524c47,1,size,timestamp,5,0x3c131c8,0x3c078d0,0x3c0f0a8)
    sites=[];blob=struct.pack('<8I',*header)
    for values in SITES:
        kind,entry,n,bias,ret,m,delta,mode=values
        before=image.read(entry,n);after=image.read(ret,m)
        instructions=list(image.disassembler.disasm(before,entry))
        if sum(i.size for i in instructions)!=n:raise ValueError('entry instruction boundary')
        if not mode and any(i.mnemonic.startswith(('j','call','ret')) or 'rip' in i.op_str for i in instructions):
            raise ValueError('entry needs relocation')
        if mode and (before[:9]!=bytes.fromhex('81e2ffffff0f89510c') or instructions[-1].mnemonic!='jmp' or int(instructions[-1].op_str,16)!=ret or after!=b'\xc3'):
            raise ValueError('definition setter changed')
        tail=list(image.disassembler.disasm(after,ret))
        if sum(i.size for i in tail)!=m:raise ValueError('return instruction boundary')
        if not mode and any(i.mnemonic.startswith(('j','call','ret')) or 'rip' in i.op_str for i in tail):raise ValueError('return needs relocation')
        site=dict(zip(('kind','entry_rva','entry_size','entry_rsp_bias','return_rva','return_size','return_stack_delta','mode'),values),entry_prefix=before.hex(),return_prefix=after.hex())
        sites.append(site);blob+=struct.pack('<8I32s32s',*values,before,after)
    globals_proof={}
    for name,at,target in [('game_data',0x57a11b,header[6]),('world',0x57a1cc,header[7]),('item_manager',0x6a159b,header[5])]:
        raw=image.read(at,7)
        if raw[:3]!=bytes.fromhex('488b05') and raw[:3]!=bytes.fromhex('488b0d'):raise ValueError('global accessor changed')
        if at+7+struct.unpack_from('<i',raw,3)[0]!=target:raise ValueError('global target changed')
        globals_proof[name]={'instruction_rva':at,'target_rva':target,'bytes':raw.hex()}
    # The local inventory path is established by this actual pickup caller.
    if image.read(0x57a122,11)!=bytes.fromhex('4c8b70084981c6d8010000'):raise ValueError('local inventory path changed')
    functions={hex(rva):image.flow(rva,2000) for rva in (0x1f0160,0x6a04f0,0x6a06b0,0x69f080,0x6a19e0,0x57a0f0,0x6a08b0)}
    if any(f['truncated'] or f['unresolved'] for f in functions.values()):raise ValueError('incomplete function flow')
    anchors=[{'rva':rva,'bytes':image.read(rva,n).hex()} for rva,n in (
        (0x1f0160,36),(0x6a04f0,27),(0x69f080,33),
        (0x6a06b0,5),(0x212e554,12),(0x292ce53,8),(0x6a0890,3),(0x6a19e0,5),
        (0x57a11b,18),(0x57a1cc,7),(0x6a159b,7))]
    result={'abi':1,'image_size':size,'pe_timestamp':timestamp,'sites':sites,'globals':globals_proof,
            'local_inventory_path':[8,0x1d8],'context_raw_bytes':{'player':128,'actor':256},'flows':functions,'anchors':anchors,
            'verified_semantics':False,'gameplay_ready':False,
            'note':'allocation is also called by restore; capture all five sites together; pointers and handles are ephemeral evidence'}
    return blob,result

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--header',type=Path)
    args=parser.parse_args();sys.path.insert(0,str(ROOT/'reinforcement-flow'))
    from inspect_native_item import Image
    blob,result=build(Image(args.exe));args.output.with_suffix('.bin').write_bytes(blob)
    args.output.with_suffix('.json').write_text(canonical(result),encoding='utf-8')
    if args.header:
        values=struct.unpack('<8I',blob[:32]);rows=[]
        for index in range(5):
            v=struct.unpack_from('<8I32s32s',blob,32+96*index)
            array=lambda raw:'{'+','.join('0x%02x'%x for x in raw)+'}'
            rows.append('{'+','.join('0x%x'%x for x in v[:8])+','+array(v[8])+','+array(v[9])+'}')
        anchors=['{0x%x,%d,%s}'%(a['rva'],len(bytes.fromhex(a['bytes'])),array(bytes.fromhex(a['bytes']))) for a in result['anchors']]
        args.header.write_text('/* Generated from the pinned executable; capture only. */\nstatic const nr_lineage_profile expected_lineage_profile={'+','.join('0x%x'%x for x in values)+',{'+','.join(rows)+'}};\n'+
            'static const struct {uint32_t rva,size;unsigned char bytes[64];} lineage_anchors[]={'+','.join(anchors)+'};\n',encoding='utf-8')
    print(canonical({'bytes':len(blob),'sites':len(result['sites']),'gameplay_ready':False,'output':str(args.output)}))

if __name__=='__main__':main()
