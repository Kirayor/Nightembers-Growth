"""Original C attachment rows -> finite native pass-through policy, no RNG."""
import argparse
import json
from pathlib import Path
import struct

PROFILE_BYTES=559648


def load_native_ordinary(catalog,readback=None,identity_resources=None):
    import importlib.util
    source=Path(__file__).resolve().parents[2]/'content-delivery/native_ordinary_resources.py'
    spec=importlib.util.spec_from_file_location('nightembers_C_native_ordinary_resources',source)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.NativeOrdinaryResources(catalog,readback or Path(catalog).with_name('profile-readback.json'),identity_resources)


def build(catalog,*,readback=None,identity_resources=None):
    content=load_native_ordinary(catalog,readback,identity_resources)
    profiles=json.loads(Path(readback or Path(catalog).with_name('profile-readback.json')).read_text(encoding='utf-8-sig')) if readback is not None or identity_resources is not None else None
    raw_attachments={v['attachment_id']:v['source_attachment'] for e in content.data['categories'] for v in e['original_variants']}
    size=len(bytes.fromhex(raw_attachments[next(iter(content.ids))]['row_hex']))
    if not 36<=size<=256:raise ValueError('native_ordinary_row_layout')
    attachments=[];effects=[]
    project={value['attachment_id']:value for value in content.project_entries.values()}
    if set(project)&set(raw_attachments):raise ValueError('native_project_original_id_collision')
    def row(table,ident,length):
        source=(project[ident]['attachment'] if ident in project else raw_attachments[ident]) if table=='attachments' else content.data['resources']['SpEffectParam'][str(ident)]
        if isinstance(source,list):
            if len(source)!=1:raise ValueError('native_ordinary_ambiguous_effect_row')
            source=source[0]
        actual=bytes.fromhex(source['row_hex'])
        if len(actual)!=length:raise ValueError('native_ordinary_row_size')
        if table=='attachments' and ident in project:
            original=project[ident]['source_attachment_id']
            if actual!=bytes.fromhex(raw_attachments[original]['row_hex']):raise ValueError('native_project_row_mismatch')
            return actual
        if profiles is not None:
            records=[profile[table].get(str(ident)) for profile in profiles.values()]
            if any(not record or record.get('matchesVanilla') is not True or bytes.fromhex(record['row_hex'])!=actual for record in records):
                raise ValueError('native_ordinary_original_readback')
        return actual
    ids=set(raw_attachments)|set(project) if identity_resources is not None else content.ids
    for ident in sorted(ids):attachments.append(struct.pack('<i256s',ident,row('attachments',ident,size)))
    for ident in sorted(map(int,content.data['resources']['SpEffectParam'])):effects.append(struct.pack('<i1024s',ident,row('effects',ident,1024)))
    if len(attachments)>128 or len(effects)>512:raise ValueError('native_ordinary_policy_capacity')
    binary=struct.pack('<8I',0x4e524e4f,1,0x7c5d600,0x69e0dc2a,len(attachments),len(effects),size,0)
    binary+=b''.join(attachments)+bytes((128-len(attachments))*260)+b''.join(effects)+bytes((512-len(effects))*1028)
    assert len(binary)==PROFILE_BYTES
    return binary,{'schema':1,'bootstrap_abi':8,'profile_bytes':len(binary),'status_rpc':38,
        'catalog':str(Path(catalog).resolve()),'readback':str(Path(readback).resolve()) if readback is not None else 'actual C serialized rows embedded in catalog',
        'identity_resources':str(Path(identity_resources).resolve()) if identity_resources is not None else None,
        'profile_readback':content.data.get('profile_readback',{}),'attachment_bytes':size,
        'attachment_count':len(attachments),'effect_count':len(effects),'actual_supported_keys':sorted(content.entries),
        'quality_mapping':{key:value['quality_mapping'] for key,value in content.entries.items()},
        'project_quality_mapping':{key:{str(tier):value['attachment_id'] for (name,tier),value in content.project_entries.items() if name==key} for key in content.entries} if project else {},
        'projection':'project-exclusive attachment at slot1, same native key/original effect chain; original IDs retain per-item ownership guards' if project else 'original ordinary attachment at slot1; ownership tracked per managed item, never a global removable namespace',
        'execution':'actual6A2E10 passive/hit/condition cache then original controller remove/apply; no synthetic condition hooks',
        'override':'original fields retained; absent override IDs never invoked as SpEffect roots',
        'result_limits':'cache/dispatch and retained native condition bits; actual conditional activation and final gameplay remain unverified'}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--catalog',type=Path,required=True);p.add_argument('--readback',type=Path);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    blob,meta=build(args.catalog,readback=args.readback);args.output.with_suffix('.bin').write_bytes(blob);args.output.with_suffix('.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({key:meta[key] for key in ('profile_bytes','attachment_count','effect_count','attachment_bytes')}))
