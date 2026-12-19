"""Build native ABI candidate input from the inspected executable, without calls."""
import json
import re
import struct
import sys
from pathlib import Path

from .protocol import ROOT, canonical


def inventory_capture_profile(image,entry):
    flow=image.flow(entry,2000)
    returns=[int(i['rva'],16) for i in flow['instructions'] if i['mnemonic']=='ret']
    if flow['truncated'] or flow['unresolved'] or len(returns)!=1:raise ValueError('inventory_return_not_unique_complete_flow')
    epilogue=returns[0]-16
    for instruction in flow['instructions']:
        if instruction['mnemonic'].startswith('j') and epilogue<int(instruction['operands'],16)<=returns[0]:
            raise ValueError('inventory_branch_bypasses_return_probe')
    prefix=bytes.fromhex('48895c2410488974241848897c242055')
    ending=bytes.fromhex('498b7b48498be3415f415e415d415c5d')
    prologue=[(i['mnemonic'],i['operands']) for i in flow['instructions'][:10]]
    if image.read(entry,16)!=prefix or image.read(epilogue,17)!=ending+b'\xc3':raise ValueError('inventory_paired_prefix_changed')
    if prologue[3:8]!=[('push',v) for v in ('rbp','r12','r13','r14','r15')] or prologue[9]!=('sub','rsp, 0x90'):
        raise ValueError('inventory_stack_delta_changed')
    binary=struct.pack('<8I',1,entry,epilogue,returns[0]+1,0xb8,0x1c8,0x304,0x2e0)+prefix+ending
    return {'abi':1,'entry_rva':entry,'return_rva':epilogue,'native_ret_rva':returns[0],
            'function_end_rva':returns[0]+1,'return_stack_delta':0xb8,'inventory_offset':0x1c8,'status_offset':0x304,'owner_raw_offset':0x2e0,
            'entry_prefix':prefix.hex(),'return_prefix':ending.hex(),'normal_returns':returns,'flow_instruction_count':len(flow['instructions']),
            'capture':'paired raw entry and native return; original epilogue/ret preserved',
            'verified_semantics':False,'unknown':['result success meaning','owner identity','creation vs copy/restore/acquisition']},binary


def lifecycle_candidates(image):
    """Executable evidence for the next capture, never a verified event list."""
    tag='CS::EquipGameData::AddInventoryEquip'.encode()+b'\0';names=[]
    for section in image.sections:
        if section['executable']:continue
        raw=image.read(section['rva'],section['rawsize'])
        names.extend(section['rva']+m.start() for m in re.finditer(re.escape(tag),raw))
    if len(names)!=1:raise ValueError('inventory_add_debug_name_not_unique')
    references=image.rip_references(names)[names[0]]
    if len(references)!=1:raise ValueError('inventory_add_name_reference_not_unique')
    add=image.function(references[0]['rva'])[0]
    vt=0x2c32488;constructors=[]
    for reference in image.rip_references([vt])[vt]:
        entry=image.function(reference['rva'])[0];body=image.flow(entry,400)['instructions']
        if any(i['mnemonic']=='mov' and i['operands']=='qword ptr [rbx + 0x10], rax' for i in body):constructors.append(entry)
    if len(constructors)!=1:raise ValueError('weapon_constructor_path_not_unique')
    ctor=constructors[0];callers=[]
    for section in image.sections:
        if not section['executable']:continue
        raw=image.read(section['rva'],section['rawsize'])
        for match in re.finditer(rb'\xe8....',raw,re.S):
            site=section['rva']+match.start()
            if site+5+struct.unpack_from('<i',match.group(),1)[0]!=ctor:continue
            entry=image.function(site)[0];flow=image.flow(entry,1200)
            if any(int(i['rva'],16)==site and i['mnemonic']=='call' for i in flow['instructions']):callers.append({'entry_rva':entry,'call_rva':site,'prefix':image.read(entry,16).hex()})
    return {'status':'static-candidates-only','callable':False,
            'inventory_add':{'entry_rva':add,'prefix':image.read(add,16).hex(),'name_rva':names[0],
                             'inventory_member_offset':0x1c8,'last_result_offset':0x304,
                             'not_proven':['native success result ABI','owner account','new generation vs existing acquisition']},
            'weapon_constructor':{'entry_rva':ctor,'prefix':image.read(ctor,16).hex(),'callers':callers,
                                  'evidence':'ctor clears +0x10; the same ctor is reached by allocation/copy/restore paths; do not mint a birth UUID from ctor entry alone'},
            'events':{'weapon.generated':'unavailable-unverified-native-creation-receipt','weapon.acquired':'unavailable-unverified-owner-and-success',
                      'weapon.upgraded':'unavailable-unverified-upgrade-lineage','enemy.defeated':'unavailable-unverified-native-credit',
                      'parry.resolved':'unavailable-unverified-native-melee-success-and-ability-source'}}


def prepare(exe, output):
    flow = ROOT / "reinforcement-flow"
    sys.path.insert(0, str(flow))
    from inspect_native_item import Image
    from native_effect_route import build
    from native_item_layout import locate_image
    image = Image(exe)
    route = build(image)
    info = locate_image(exe)
    entries = [("actor_apply_wrapper", 0x3C8A40), ("remove_owned_node", 0x50B5B0),
               ("item_update", 0x6A23E0), ("item_rebuild", 0x6A2E10)]
    rvas = [entry[1] for entry in entries]
    prefixes = [image.read(rva, 16) for rva in rvas]
    record = {"v": 1, "status": "static-profile-only", "callable": False, "image_size": info["image_size"],
              "pe_timestamp": info["pe_timestamp"], "controller_vtable_rva": int(route["controller_vtable_rva"], 16),
              "entries": [{"name": name, "rva": rva, "prefix": prefix.hex()} for (name, rva), prefix in zip(entries, prefixes)],
              "hook": {"name": "controller_apply", "rva": 0x512660, "prefix": image.read(0x512660, 16).hex()},
              "lifecycle_candidates":lifecycle_candidates(image),
              "unverified": ["native-call ABI", "engine-thread exclusion", "actor/controller ownership", "private-row consumption", "attachment actor refresh"]}
    capture,capture_bytes=inventory_capture_profile(image,record['lifecycle_candidates']['inventory_add']['entry_rva'])
    record['lifecycle_candidates']['inventory_add']['paired_capture']=capture
    output = Path(output); output.mkdir(parents=True, exist_ok=True)
    (output/"native-profile.json").write_text(canonical(record), encoding="utf-8")
    # nr_route_profile: 4 uint32 header + 4 RVAs + 4*16 bytes.
    binary = struct.pack("<8I", 1, record["image_size"], record["pe_timestamp"], record["controller_vtable_rva"], *rvas) + b"".join(prefixes)
    (output/"native-profile.bin").write_bytes(binary)
    (output/'capture-profile.json').write_text(canonical(capture),encoding='utf-8')
    (output/'capture-profile.bin').write_bytes(capture_bytes)
    from .native_scheduler import discover
    scheduler,scheduler_bytes=discover(image)
    (output/"scheduler-profile.json").write_text(canonical(scheduler),encoding="utf-8")
    (output/"scheduler-profile.bin").write_bytes(scheduler_bytes)
    return record
