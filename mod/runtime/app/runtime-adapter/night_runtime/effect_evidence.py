"""Summarize existing eleven-site frames; never connect to a process or write it."""
import json
from pathlib import Path


SLOT_SOURCES=(0,2,4,1,3,5)
HP_CALLERS={0x428c96:'primary_maximum',0x428ced:'secondary_maximum',0x428d08:'conditional_maximum'}
PHYSICAL_CALLERS={0x503130,0x5026b4}


def _merge_ranges(values):
    merged=[]
    for start,end in sorted(set(tuple(v) for v in values),key=lambda v:(v[0],float('inf') if v[1] is None else v[1])):
        if merged and (merged[-1][1] is None or start<=merged[-1][1]+1):
            merged[-1][1]=None if end is None or merged[-1][1] is None else max(end,merged[-1][1])
        else:merged.append([start,end])
    return merged


def summarize(directory):
    directory=Path(directory);packets=[];records={};conflicts=[];missing=[];prefixes=[];unread=[];errors=[];coverage={}
    paths=sorted(directory.glob('sample-*.json'))
    paths+=[directory/name for name in ('effect-failed-sample.json','effect-tail.json') if (directory/name).is_file()]
    for path in paths:
        value=json.loads(path.read_text(encoding='utf-8'));packet=value.get('effect_results') or value.get('native_host',{}).get('effect_results')
        if not packet:continue
        packets.append(packet);process=value.get('process',{});capture=packet.get('capture') or {}
        scope=(process.get('pid'),capture.get('process_started'),capture.get('epoch'))
        covered=coverage.setdefault(scope,{'sequences':set(),'first':None,'high':None})
        if any(type(v) is not int or v<=0 for v in scope):errors.append({'file':path.name,'reason':'source_scope_unavailable','scope':scope})
        if capture.get('process_started')!=process.get('process_started'):errors.append({'file':path.name,'reason':'source_process_mismatch','scope':scope})
        first=capture.get('first_sequence')
        if first is not None:
            if type(first) is int and first>0:covered['first']=first if covered['first'] is None else min(first,covered['first'])
            else:errors.append({'file':path.name,'reason':'source_first_sequence_invalid','scope':scope})
        observed=False;watermarks=[]
        for field,value in (('last_sequence',capture.get('last_sequence')),('drain_target_sequence',packet.get('drain_target_sequence')),
                            ('after_sequence',packet.get('after_sequence')),('next_sequence',packet.get('next_sequence'))):
            if value is None:continue
            if type(value) is not int or value<0:errors.append({'file':path.name,'reason':'source_watermark_invalid','field':field,'scope':scope});continue
            watermarks.append(value)
            if field in ('last_sequence','drain_target_sequence'):observed=True
            last=capture.get('last_sequence')
            if type(last) is int and last>=0 and value>last:errors.append({'file':path.name,'reason':'watermark_above_capture','field':field,'scope':scope})
        if not observed:errors.append({'file':path.name,'reason':'source_watermark_unavailable','scope':scope})
        if watermarks:covered['high']=max(watermarks+[covered['high'] or 0])
        missing.extend(packet.get('missing_sequence_ranges',[]));unread.extend(packet.get('unread_sequence_ranges',[]))
        if packet.get('missing_prefix'):prefixes.append(packet['missing_prefix'])
        if packet.get('read_complete') is not True or capture.get('lost'):errors.append({'file':path.name,'reason':packet.get('reason','source_lost_or_unread')})
        for record in packet.get('records',[]):
            sequence=record.get('sequence')
            if type(sequence) is not int or sequence<=0:errors.append({'file':path.name,'reason':'record_sequence_invalid','scope':scope});continue
            covered['sequences'].add(sequence);key=scope+(sequence,)
            if watermarks and sequence>max(watermarks):errors.append({'file':path.name,'reason':'record_above_watermark','scope':scope,'sequence':sequence})
            if key in records and records[key]['record']!=record:conflicts.append({'scope':scope,'sequence':record['sequence']})
            else:records[key]={'record':record,'file':path.name,'scope':scope}
    # A file's cursor or read_complete flag cannot stand in for serialized
    # records. Include empty packets in generation boundaries and demand every
    # retained sequence through the highest observed/cursor watermark.
    for scope,covered in coverage.items():
        sequences=sorted(covered['sequences']);first=covered['first'] or 1
        if sequences:first=min(first,sequences[0])
        if first>1:prefixes.append([1,first-1])
        cursor=first;target=max([covered['high'] or 0]+sequences[-1:]);gaps=[]
        for sequence in sequences:
            if sequence>cursor:gaps.append([cursor,sequence-1])
            cursor=sequence+1
        if cursor<=target:gaps.append([cursor,target])
        if gaps:
            missing.extend(gaps);errors.append({'reason':'serialized_sequence_gap','scope':scope,'missing_sequence_ranges':gaps})
    if len(coverage)>1:errors.append({'reason':'source_scope_changed','scopes':list(coverage)})
    missing=_merge_ranges(missing);prefixes=_merge_ranges(prefixes);unread=_merge_ranges(unread)
    source_facts=[];hp_reads=[];physical_reads=[]
    for entry in sorted(records.values(),key=lambda v:(str(v['scope']),v['record']['sequence'])):
        record=entry['record'];point=record.get('after') or {};before=record.get('before') or {}
        if record.get('state')!=1 or point.get('local_actor')!=1:continue
        base={'file':entry['file'],'scope':entry['scope'],'sequence':record['sequence'],'caller':record.get('caller',0),'actor':point.get('actor')}
        if record['kind'] in (18,21) and point.get('status',0)&6==6 and point.get('matches')==1:
            source=point['source'];slot=SLOT_SOURCES.index(source) if source in SLOT_SOURCES else None
            role='weapon_slot_apply' if record['kind']==18 and record.get('caller')==0x51270b and slot is not None else 'node_source_only'
            source_facts.append(dict(base,effect_id=point['effect_id'],source=source,slot=slot if role=='weapon_slot_apply' else None,
                                     role=role,node=point.get('node'),parameter=point.get('row')))
        if record['kind']==20:
            hp_reads.append(dict(base,stage=HP_CALLERS.get(record.get('caller'),'other_caller'),rate=record.get('return_f32'),
                hp_before=before.get('hp') if before.get('hp_status')==1 else None,max_before=before.get('max_hp') if before.get('hp_status')==1 else None,
                hp_after=point.get('hp') if point.get('hp_status')==1 else None,max_after=point.get('max_hp') if point.get('hp_status')==1 else None))
        if record['kind']==21:
            physical_reads.append(dict(base,natural_damage_caller=record.get('caller') in PHYSICAL_CALLERS,
                                       effect_id=point.get('effect_id'),source=point.get('source'),rate=record.get('return_f32')))
    complete=bool(packets) and not (errors or conflicts or missing or unread)
    return {'status':'raw-evidence' if packets else 'unavailable','reason':None if packets else 'effect_trace_not_recorded',
            'record_count':len(records),'read_complete':complete,'full_history':complete and not prefixes,
            'missing_sequence_ranges':missing,'missing_prefixes':prefixes,'unread_sequence_ranges':unread,'errors':errors,'conflicts':conflicts,
            'source_facts':source_facts,'hp_reads':hp_reads,'physical_reads':physical_reads,
            'limits':['source16 has no ownership assignment; generic direct 3C80A0 calls bypass the actor-apply hook',
                      'HP getter return precedes the primary maximum write; the following secondary call can observe that write',
                      'eleven sites do not capture refresh DL policy or the final target damage'],
            'game_applied':False,'verified_semantics':False}
