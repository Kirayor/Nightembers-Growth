"""Disk-only evidence for the remaining single-player provider prerequisites."""
import argparse
import re
import struct
import sys
from pathlib import Path
from .protocol import ROOT,canonical


def build(image):
    names={'GetSp':0x851d0,'GetMp':0x852b0,'GetHp':0x85320,'GetHpRate':0x85390,'GetCurrentEquipWeaponId':0x895a0}
    bindings={}
    for name,entry in names.items():
        instructions=image.flow(entry,80)['instructions'];wrappers=[]
        for instruction in instructions[:5]:
            rva=int(instruction['rva'],16)
            if instruction['mnemonic']=='lea' and instruction['operands'].startswith('rax, [rip'):
                raw=image.read(rva,7);target=rva+7+struct.unpack_from('<i',raw,3)[0]
                if any(s['executable'] and s['rva']<=target<s['rva']+s['rawsize'] for s in image.sections):wrappers.append(target)
        if len(wrappers)!=1:raise ValueError('script_binding_callback_changed:'+name)
        wrapper=wrappers[0];bindings[name]={'registration_rva':entry,'callback_rva':wrapper,'flow':image.flow(wrapper,180),
                                         'status':'candidate; indirect character virtual target not resolved to a verified local player binding'}
    callers=[];target=0x1f0160
    for section in image.sections:
        if not section['executable']:continue
        raw=image.read(section['rva'],section['rawsize'])
        for match in re.finditer(rb'\xe8....',raw,re.S):
            site=section['rva']+match.start()
            if site+5+struct.unpack_from('<i',match.group(),1)[0]!=target:continue
            entry=image.function(site)[0];flow=image.flow(entry,1600)
            if not any(int(i['rva'],16)==site and i['mnemonic']=='call' for i in flow['instructions']):continue
            after=[{'rva':hex(i.address),'mnemonic':i.mnemonic,'operands':i.op_str} for i in image.disassembler.disasm(image.read(site+5,96),site+5,count=12)]
            callers.append({'entry_rva':entry,'call_rva':site,'after_call':after,'caller_flow_complete':not flow['truncated'] and not flow['unresolved']})
    hp=image.flow(0x426de0,20)
    if [(i['mnemonic'],i['operands']) for i in hp['instructions'][:2]]!=[('movd','xmm0, dword ptr [rcx + 0x140]'),('movd','xmm1, dword ptr [rcx + 0x144]')]:raise ValueError('hp_accessor_changed')
    inventory_flows={hex(rva):image.flow(rva,800) for rva in (0x1f0160,0x1f5470,0x1f62a0,0x1f4ff0,0x754410,0x6c1e60,0x754030,0x754040,0x7540a0,0x7540b0,0x754180,0x754ae0,0x754b70,0x6a04f0)}
    return {'status':'static-provider-prerequisites','gameplay_ready':False,'callable':False,
            'resource_bindings':bindings,'hp':{'getter_rva':0x426de0,'paths':{'hp':[0x1b8,0,0x140],'max_hp':[0x1b8,0,0x144]},'format':'signed32',
            'meaning':'HP/current maximum semantics established by named ratio getter; actor/session/account identity remains unverified','flow':hp},
            'inventory_results':{'entry_rva':target,'return_rva':0x1f05de,'callers':callers,
            'layout':{'entry_size':20,'entry_offsets':{'handle':0,'resolved_definition':4,'quantity':8,'quantity_change_serial':12},
                      'header_offsets':{'primary_capacity':0x1c,'alternate_capacity':0x0c,'primary_array':0x40,'alternate_array':0x30}},
            'branches':{'stack_existing':{'lookup_rva':0x1f5470,'update_rva':0x1f4ff0,'return_index_from':'ESI',
                       'status_2':'requested quantity not fully accepted; return remains -1'},
                       'insert':{'rva':0x1f62a0,'return_index_from':'EAX','status_4':'negative insert return'},
                       'return_contract':'signed index or -1; a nonnegative index alone does not prove creation or player acquisition'},
            'flows':inventory_flows,
            'creation_exclusions':{'allocate_function':0x6a04f0,'restore_function':0x69f080,'copy_function':0x6a06b0,
                'reason':'weapon constructor is shared by allocation, restore and copy; inventory insert and quantity updates do not expose a persistent birth receipt'},
            'native_consumer':'bootstrap on_phase -> nr_inventory_provider_phase -> paired hook results -> admitted current-entry readback; diagnostic evidence only',
            'missing':'player/account ownership and persistent creation lineage; no durable token or domain-key agreement from an inventory index/current entry'},
            'attachment_refresh':{'item_update_rva':0x6a23e0,'rebuild_rva':0x6a2e10,'controller_apply_rva':0x512660,
            'evidence':'item update calls cache rebuild; actor application is a separate controller route',
            'missing':'actual caller ABI/slot/source and character activation after refreshing this owned item; cache rebuild alone is insufficient'},
            'legacy_suppression':{'exact_node_remove_rva':0x50b5b0,'remove_source_rva':0x5056d0,
            'missing':'observe current actor listeners/children and match a proven namespace before exact removal; static legacy candidate IDs are not live suppression proof'},
            'death_and_kill':{'missing':'native final death versus downed state; enemy spawn identity and eligible credited player receipt',
            'excluded':['HP=0','GetSoul/GetSoulForReward names or rune balance delta','arbitrary damage packet flag','skill activation']},
            'attributes':{'status':'unavailable','missing':'verified final eight getters plus a separately observed baseline without Nightembers; do not infer either from planned effects'},
            'identity':{'status':'unavailable','missing':'native stable session/account/creation receipts and journal-key agreement before actor/item admission'}}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--exe',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();sys.path.insert(0,str(ROOT/'reinforcement-flow'))
    from inspect_native_item import Image
    result=build(Image(args.exe));args.output.write_text(canonical(result),encoding='utf-8')
    print(canonical({'status':result['status'],'inventory_callers':len(result['inventory_results']['callers']),'resources':list(result['resource_bindings']),'output':str(args.output)}))


if __name__=='__main__':main()
