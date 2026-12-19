"""One bounded read-only capture for native field/token investigation.

Module RTTI and raw words remain candidates. No event, ownership, durable item,
selected equipment, final attribute or field meaning is inferred from numbers.
"""
import struct
from native_item_layout import locate_image,item_records
from item_effect_cache import read_cache
from process_reader import process_info,ReadOnlyProcess

# Current NR's named GetHpRate binding -> wrapper -> actor/module path ->
# signed HP / maximum HP division. Validate each link in the target image;
# this is independent of the ER struct reference and of B's planned values.
HP_READ_SIGNATURES={
    0x8f782:bytes.fromhex('488d05574f280048890530a68f03'),
    0x8f7ab:bytes.fromhex('4c8d05bebab602'),
    0x2bfb270:b'GetHpRate\0',
    0x3146e0:bytes.fromhex('488b4908e9376bffff'),
    0x30b294:bytes.fromhex('488b80b8010000488b084883c4205fe938bb1100'),
    0x426de0:bytes.fromhex('660f6e8140010000660f6e89440100000f5bc00f5bc9f30f5ec1c3'),
}


def actor_resources(memory,info,actor,modules):
    """Read proven HP fields of this actor hint; never establish player identity."""
    missing={'status':'unavailable','fields':{},'actual_attributes':None,'verified_player_identity':False}
    if not actor:return dict(missing,reason='actor_hint_not_observed')
    try:
        options=modules.get('candidates',[])
        if len(options)!=1 or options[0].get('owner_offset')!=0x1b8:raise ValueError('resource_module_path_unverified')
        container=options[0]['container']
        data=next((m for m in options[0]['modules'] if m['slot_offset']==0 and m['rtti']=='.?AVCSChrDataModule@CS@@' and m.get('status')=='raw_candidate'),None)
        if data is None:raise ValueError('resource_data_module_not_observed')
        base=info['base']
        for rva,expected in HP_READ_SIGNATURES.items():
            if rva+len(expected)>info['size'] or memory.read(base+rva,len(expected))!=expected:raise ValueError('resource_accessor_path_changed')
        address=data['address']
        if memory.u64(actor+0x1b8)!=container or memory.u64(container)!=address:raise ValueError('resource_actor_graph_changed')
        vtable=(data['words'][1]<<32)|data['words'][0]
        if memory.u64(address)!=vtable:raise ValueError('resource_data_module_changed')
        raw=memory.read(address+0x140,8);hp,maximum=struct.unpack('<2i',raw)
        if hp<0 or maximum<=0 or hp>maximum:raise ValueError('resource_value_out_of_range')
        if raw!=memory.read(address+0x140,8) or memory.u64(actor+0x1b8)!=container or memory.u64(container)!=address or memory.u64(address)!=vtable:raise ValueError('resource_snapshot_changed')
        return {'status':'captured','actor_hint':actor,'fields':{'hp':hp,'max_hp':maximum},'verified_field_semantics':True,
                'verified_player_identity':False,'actual_attributes':None,'source':'native_GetHpRate_binding_and_accessors',
                'native_paths':{'hp':[0x1b8,0,0x140],'max_hp':[0x1b8,0,0x144]},'format':'s32',
                'accessor_rva':0x426de0}
    except (OSError,ValueError,KeyError,IndexError) as exc:return dict(missing,reason=str(exc))


def module_name(memory,info,address):
    base,size=info['base'],info['size'];vtable=memory.u64(address)
    if not base+8<=vtable<base+size:raise ValueError('vtable_outside_game_image')
    locator=memory.u64(vtable-8)
    if not base<=locator<base+size:raise ValueError('locator_outside_game_image')
    signature,_offset,_constructor,type_rva,_hierarchy,self_rva=struct.unpack('<6I',memory.read(locator,24))
    if signature!=1 or locator-self_rva!=base:raise ValueError('RTTI_image_identity_mismatch')
    raw=memory.read(base+type_rva+16,160)
    if b'\0' not in raw:raise ValueError('RTTI_name_unterminated')
    return raw.split(b'\0',1)[0].decode('ascii')


def actor_modules(memory,info,actor):
    options=[]
    for owner_offset in (0x1b8,0x190):
        try:
            container=memory.u64(actor+owner_offset);raw=memory.read(container,0x120);modules=[]
            for slot in range(0,len(raw),8):
                address=struct.unpack_from('<Q',raw,slot)[0]
                if not 0x10000<=address<0x800000000000 or address%8:continue
                try:
                    name=module_name(memory,info,address)
                    if 'Module' not in name:continue
                    entry={'slot_offset':slot,'address':address,'rtti':name,'verified_field_meaning':False}
                    if any(key in name for key in ('Data','Param','Equip','Resist','SpEffect','Player','Status')):
                        data=memory.read(address,0x240)
                        if data!=memory.read(address,0x240):entry['status']='unstable'
                        else:entry.update(status='raw_candidate',words=list(struct.unpack('<144I',data)))
                    modules.append(entry)
                except (OSError,ValueError):continue
            if len(modules)>=6 and raw==memory.read(container,0x120) and memory.u64(actor+owner_offset)==container:
                options.append({'owner_offset':owner_offset,'container':container,'modules':modules})
        except (OSError,ValueError):continue
    return {'status':'candidate' if len(options)==1 else 'unavailable','candidates':options,
            'reason':None if len(options)==1 else 'module_container_not_unique_or_not_stable','actual_attributes':None}


def capture(actor=None,limit=512):
    if not 1<=limit<=512:raise ValueError('raw item capture limit must be 1..512')
    info=process_info();locator=locate_image(info['path']);records=[];skipped=[]
    with ReadOnlyProcess(info['pid'],info['process_started']) as memory:
        expected=bytes.fromhex(locator['instruction_hex'])
        if info['size']!=locator['image_size'] or memory.read(info['base']+locator['instruction_rva'],len(expected))!=expected:raise ValueError('runtime_item_locator_mismatch')
        pointer=info['base']+locator['pointer_rva'];manager=memory.u64(pointer)
        if not manager:raise ValueError('item_manager_not_ready')
        found=item_records(memory,manager,skipped)
        for record in found[:limit]:
            try:
                raw=memory.read(record['address'],96)
                if raw!=memory.read(record['address'],96) or struct.unpack_from('<II',raw,8)!=(record['handle'],record['definition']):
                    skipped.append({'slot':record['slot'],'reason':'record_changed'});continue
                records.append(dict(record,words=list(struct.unpack('<24I',raw)),cache=read_cache(memory,info['base'],record,raw)))
            except (OSError,ValueError):skipped.append({'slot':record['slot'],'reason':'unreadable'})
        modules=actor_modules(memory,info,actor) if actor else {'status':'unavailable','reason':'actor_hint_not_observed','actual_attributes':None}
        resources=actor_resources(memory,info,actor,modules)
        if memory.u64(pointer)!=manager:raise ValueError('manager_changed_during_capture')
    return {'origin':'game','kind':'raw-native-investigation','process':info,'manager':manager,'records':records,'skipped':skipped,
            'truncated_records':max(0,len(found)-limit),'total_records':len(found),'records_complete':not skipped and len(found)<=limit,
            'actor_hint':actor,'actor_modules':modules,'actor_resources':resources,
            'verified_identity':False,'verified_field_semantics':False,'game_applied':False}
