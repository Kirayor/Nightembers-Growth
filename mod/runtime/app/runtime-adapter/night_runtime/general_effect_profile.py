"""Actual C template rows -> finite typed policy; never infer trigger success."""
import argparse
import json
from pathlib import Path
import struct
import sys

FORMATS={'f':1,'i':2,'I':3,'h':4,'H':5,'b':6,'B':7}
MAX_FIELDS=48;MAX_TEMPLATES=192


def read_filter(row,layout):
    offset=layout['offset'];size=layout['storageWidth']
    if layout.get('bitSize')==1:
        mask=layout.get('bitMask')
        if type(mask) is not int or not mask or mask&(mask-1):raise ValueError('single bit needs its complete bitMask')
        return int(bool(int.from_bytes(row[offset:offset+size],'little')&mask))
    return int.from_bytes(row[offset:offset+size],'little',signed=layout.get('valueType') in ('SByte','Int16','Int32'))


def build(resource,*,mapping,registry):
    data=json.loads(Path(resource).read_text(encoding='utf-8-sig'));content=json.loads(Path(mapping).read_text(encoding='utf-8-sig'));ids=json.loads(Path(registry).read_text(encoding='utf-8-sig'))
    if data.get('schema')!=1 or data.get('row_bytes')!=1024 or data.get('listener_free_verified') is not True:raise ValueError('C actual listener-free execution resource required')
    layout=data['numeric_layout']
    if layout!=content['fields'] or data['revision']!=content['revision']:raise ValueError('C numeric schema/map mismatch')
    fields=sorted(layout);indices={name:i for i,name in enumerate(fields)}
    if len(fields)>MAX_FIELDS:raise ValueError('too many fields')
    schema=b''.join(struct.pack('<2I',layout[name]['offset'],FORMATS[layout[name]['format']]) for name in fields)
    schema+=bytes((MAX_FIELDS-len(fields))*8)
    entries=[];resources={};all_ids=set()
    for logical,value in sorted(data['resources'].items()):
        expected=content['resources'][logical]
        if value['template_ids']!=expected['template_ids'] or value['filters']!=expected.get('filters',{}) or value['filters_readback']!=value['filters']:raise ValueError('C template/filter map mismatch: '+logical)
        allowed=value['numeric_fields'];mask=sum(1<<indices[name] for name in set(allowed))
        if not mask:raise ValueError('empty effect mask')
        for actor,ident in enumerate(value['template_ids']):
            if ids['native.'+logical+'.actor'+str(actor)]!=ident or ident in all_ids:raise ValueError('C registered template ID mismatch')
            row_info=next(v for v in value['rows'] if v['id']==ident);row=bytes.fromhex(row_info['row_hex'])
            if len(row)!=1024:raise ValueError('C template row size')
            for offset in (260,292,296,300,780):
                if struct.unpack_from('<i',row,offset)[0]!=-1:raise ValueError('C template chains are not disabled')
            if struct.unpack_from('<f',row,8)[0]!=-1:raise ValueError('persistent template lifetime required')
            for key,actual in value['filters'].items():
                if read_filter(row,data['filter_layout'][key])!=actual:raise ValueError('actual serialized filter mismatch: '+logical+'.'+key)
            entries.append((ident,struct.pack('<i3I',ident,mask&0xffffffff,mask>>32,0)+row));all_ids.add(ident)
        resources[logical]={'template_ids':value['template_ids'],'numeric_fields':allowed,'filters':value['filters'],
            'verification':'complete actor-owned row and configured-filter readback; five attack getters and HP/FP/stamina caches additionally verified where applicable',
            'condition_activation':'B HP condition observed when supplied; native action context and final combat effect not established by row presence'}
    if set(resources)!=set(content['resources']) or len(entries)>MAX_TEMPLATES:raise ValueError('incomplete C resource set')
    binary=struct.pack('<8I',0x4e524745,1,0x7c5d600,0x69e0dc2a,len(fields),len(entries),0,0)+schema
    binary+=b''.join(blob for _,blob in sorted(entries))+bytes((MAX_TEMPLATES-len(entries))*1040)
    assert len(binary)==200096
    return binary,{'schema':1,'bootstrap_abi':7,'policy_bytes':len(binary),'fields':fields,'numeric_layout':layout,
        'template_count':len(entries),'logical_count':len(resources),'resources':resources,'status_rpc':37,
        'runtime_semantics':'candidate parameter application/readback; source/event/condition and final-damage validation remain separate',
        'C_resource':str(Path(resource).resolve())}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--resource',type=Path,required=True);p.add_argument('--map',type=Path,required=True);p.add_argument('--registry',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--header',type=Path);p.add_argument('--exe',type=Path)
    p.add_argument('--resource-header',type=Path);args=p.parse_args()
    blob,meta=build(args.resource,mapping=args.map,registry=args.registry)
    args.output.with_suffix('.bin').write_bytes(blob);args.output.with_suffix('.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
    if args.header:
        rows=['{%d,%d}'%(meta['numeric_layout'][name]['offset'],FORMATS[meta['numeric_layout'][name]['format']]) for name in meta['fields']]
        args.header.write_text('/* C actual numeric schema, finite declared fields only. */\nstatic const struct {uint32_t offset,format;} general_field_schema[]={'+','.join(rows)+'};\n',encoding='utf-8')
    if args.resource_header:
        if args.exe is None:raise ValueError('resource witnesses require the pinned executable')
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'reinforcement-flow'));from inspect_native_item import Image
        image=Image(args.exe)
        witnesses=[(0x140,0x428cb8),(0x144,0x428cb2),(0x150,0x428db9),(0x154,0x428db3),(0x15c,0x428e6d),(0x160,0x428e67)]
        rows=[]
        for offset,rva in witnesses:
            code=image.read(rva,16);instruction=next(image.disassembler.disasm(code,rva))
            if '[rdi + '+hex(offset)+']' not in instruction.op_str:raise ValueError('resource cache field witness drift')
            rows.append('{0x%x,0x%x,{%s}}'%(offset,rva,','.join(str(v) for v in code)))
        args.resource_header.write_text('/* Exact read/write witnesses in the already pinned 428BF0 resource refresh body; not callable getters. */\nstatic const struct {uint32_t offset,rva;unsigned char prefix[16];} resource_field_witnesses[]={'+','.join(rows)+'};\n',encoding='utf-8')
    print(json.dumps({'bytes':len(blob),'logical':meta['logical_count'],'templates':meta['template_count'],'fields':len(meta['fields'])}))


if __name__=='__main__':main()
