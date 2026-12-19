"""Locate Nightreign's own task registration and name table, not ER RVAs."""
import re
import struct

from .protocol import Rejected


def runtime_group_route(image,register_rva):
    """Verify the NR enum -> runtime object -> queued token path."""
    routes=[]
    for call in image.flow(register_rva)["instructions"]:
        if call["mnemonic"]!="call":continue
        try:address=int(call["operands"],16)
        except ValueError:continue
        instructions=image.flow(address,100)["instructions"]
        pairs={(i["mnemonic"],i["operands"]) for i in instructions}
        required={("cmp","r8d, 0x9b"),("movsxd","rax, r8d"),("mov","rcx, qword ptr [rcx + rax*8 + 8]"),("mov","r8, r9")}
        if not required<=pairs:continue
        for jump in instructions:
            if jump["mnemonic"]!="jmp":continue
            try:queue=int(jump["operands"],16)
            except ValueError:continue
            queued=image.flow(queue,100)["instructions"]
            if any(i["mnemonic"]=="mov" and i["operands"]=="eax, dword ptr [rcx + 0x54]" for i in queued):
                routes.append({"index_rva":address,"queue_rva":queue,"manager_slot_offset":8,"runtime_token_offset":0x54,
                               "index_prefix":image.read(address,16).hex(),"queue_prefix":image.read(queue,16).hex(),
                               "comparison":"exact runtime token from manager[phase_id + 1], not masked static phase_id"})
    if len(routes)!=1:raise Rejected("native_task_runtime_token_route_not_unique")
    return routes[0]


def registration_manager_route(image,register_rva,index_rva):
    """Read the singleton used by registration itself, not its caller's RCX."""
    loads=[]
    for offset in (0x19,0x4c):
        rva=register_rva+offset;code=image.read(rva,7)
        if code[:3]!=bytes.fromhex('488b0d'):
            raise Rejected('native_task_registration_manager_load_changed')
        loads.append({'rva':rva,'bytes':code.hex(),
                      'global_rva':rva+7+struct.unpack_from('<i',code,3)[0]})
    if loads[0]['global_rva']!=loads[1]['global_rva']:
        raise Rejected('native_task_registration_manager_reload_mismatch')
    arguments=image.read(register_rva+0x53,16)
    if arguments[:12]!=bytes.fromhex('4c8bcb488d542420448bc7e8') or register_rva+0x63+struct.unpack_from('<i',arguments,12)[0]!=index_rva:
        raise Rejected('native_task_registration_manager_index_path_changed')
    if image.read(register_rva+0x20,5)!=bytes.fromhex('4885c9752e'):
        raise Rejected('native_task_registration_manager_branch_changed')
    return {'global_rva':loads[0]['global_rva'],'loads':loads,
            'index_call_rva':register_rva+0x5e,'index_rva':index_rva,
            'arguments':arguments.hex(),'incoming_rcx_used_as_manager':False}


def discover(image,phase="ChrIns_PostPhysicsSafe"):
    text=next(s for s in image.sections if s["name"]==".text")
    code=image.read(text["rva"],text["rawsize"])
    pattern=rb'\xe8....\x48\x8b\x0d....\x4c\x8b\xc7\x8b\xd3\xe8....'
    hits=list(re.finditer(pattern,code,re.S))
    if len(hits)!=1:raise Rejected("native_task_register_locator_not_unique")
    match=hits[0];site=text["rva"]+match.start()
    locator_global_rva=site+12+struct.unpack_from("<i",match.group(),8)[0]
    register_rva=site+22+struct.unpack_from("<i",match.group(),18)[0]
    body=image.disasm(register_rva,100)
    if not any(i["mnemonic"]=="mov" and i["operands"]=="rbx, r8" for i in body["instructions"]):raise Rejected("native_task_argument_path_changed")
    group_route=runtime_group_route(image,register_rva)
    manager_route=registration_manager_route(image,register_rva,group_route['index_rva'])
    global_rva=manager_route['global_rva']
    strings=[]
    for section in image.sections:
        if section["executable"]:continue
        raw=image.read(section["rva"],section["rawsize"])
        needle="FrameBegin\0".encode("utf-16le")
        strings.extend(section["rva"]+m.start() for m in re.finditer(re.escape(needle),raw))
    tables=[]
    for name_rva in strings:
        pointer=struct.pack("<Q",image.base+name_rva)
        for section in image.sections:
            if section["executable"]:continue
            raw=image.read(section["rva"],section["rawsize"])
            for m in re.finditer(re.escape(pointer),raw):
                start=section["rva"]+m.start()-8;entries=[];seen=set()
                for j in range(256):
                    try:
                        row=image.read(start+32*j,32);group=struct.unpack_from("<I",row)[0];name=struct.unpack_from("<Q",row,8)[0]-image.base
                        label=image.read(name,192).decode("utf-16le",errors="strict").split("\0")[0]
                    except (ValueError,UnicodeError,struct.error):break
                    if group in seen or group>1024 or not label or not re.fullmatch(r"[A-Za-z0-9_]+",label):break
                    seen.add(group);entries.append({"id":group,"name":label,"record_rva":start+32*j,"name_rva":name})
                if len(entries)>50 and entries[0]["id"]==0 and any(e["name"]==phase for e in entries):tables.append(entries)
    if len(tables)!=1:raise Rejected("native_task_name_table_not_unique")
    entries=tables[0];selected=next(e for e in entries if e["name"]==phase)
    start,end=image.function(site)
    constructor=image.read(start,end-start)
    vtables=[]
    for m in re.finditer(rb'\x48\x8d\x05....\x48\x89\x07',constructor,re.S):
        address=start+m.start();vtable=address+7+struct.unpack_from("<i",m.group(),3)[0]
        try:
            klass,_destructor,execute=struct.unpack("<3Q",image.read(vtable,24))
            klass-=image.base;execute-=image.base
            if image.read(execute,4)==bytes.fromhex("488b4910"):vtables.append((vtable,klass))
        except (ValueError,struct.error):continue
    if len(vtables)!=1:raise Rejected("native_task_vtable_path_unverified")
    vtable,klass=vtables[0]
    profile={"abi":1,"register_rva":register_rva,"global_rva":global_rva,"phase_id":selected["id"],
             "phase_record_rva":selected["record_rva"],"phase_name_rva":selected["name_rva"],"get_class_rva":klass,"data_group_offset":16,
             "register_prefix":image.read(register_rva,16).hex(),"class_prefix":image.read(klass,16).hex(),
             "runtime_group_route":group_route,
             "registration_manager_route":manager_route,"locator_caller_global_rva":locator_global_rva,
             "phase_name":phase,"task_vtable_rva":vtable,"groups":entries,"status":"static-candidate-registration-probe-required","callable":False,
             "unverified":["registration concurrency contract","phase graph exclusion","scene lifetime"]}
    binary=struct.pack("<8I",*(profile[k] for k in ("abi","register_rva","global_rva","phase_id","phase_record_rva","phase_name_rva","get_class_rva","data_group_offset")))
    return profile,binary+bytes.fromhex(profile["register_prefix"])+bytes.fromhex(profile["class_prefix"])
