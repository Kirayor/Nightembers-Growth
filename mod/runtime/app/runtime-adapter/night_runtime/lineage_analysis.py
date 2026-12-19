"""Summarize observed native pickup/definition lineage, without emitting events."""
import argparse
import json
import struct
from pathlib import Path
from .protocol import canonical


def summarize(directory):
    directory=Path(directory);records={};gaps=[];unavailable=[];processes={};origins=set();last_packets={}
    timeline=directory/'native-timeline.jsonl'
    if timeline.is_file():
        for line in timeline.read_text(encoding='utf-8-sig').splitlines():
            value=json.loads(line)
            if value.get('status')=='unavailable':unavailable.append({'elapsed_ms':value.get('elapsed_ms'),'reason':value.get('reason')})
    for path in sorted(directory.glob('sample-*.json')):
        sample=json.loads(path.read_text(encoding='utf-8-sig'));process=sample.get('process',{})
        generation=(process.get('pid'),process.get('process_started'));origins.add(sample.get('origin','unknown'))
        packet=sample.get('native_host',{}).get('lineage_results',{})
        if packet:
            processes[str(generation)]=process;last_packets[generation]=packet
        if packet.get('status')!='raw-evidence':unavailable.append({'sample':path.name,'reason':packet.get('reason','lineage packet absent')});continue
        processes[str(generation)]=process
        gaps.extend({'process':process,'range':gap} for gap in packet.get('missing_sequence_ranges',[]))
        for record in packet.get('records',[]):records[(generation,record['sequence'])]=(generation,record)
    by_call={(generation,r['call_id']):r for generation,r in records.values() if r['call_id']}
    allocations={};allocation_records=[];copies=[];adds=[];changes=[];incomplete=[]
    for generation,r in records.values():
        kind=r['entry']['kind'];scope=processes.get(str(generation),{})
        if r['state']!=1:
            incomplete.append({'process':scope,'sequence':r['sequence'],'state':r['state'],'reason':r['reason']});continue
        before=r['before'];after=r['after'];item=after['item']
        stack=r['entry'].get('stack');image_base=scope.get('base')
        caller_rva=stack[0]-image_base if stack and image_base else None
        base={'process':scope,'sequence':r['sequence'],'call_id':r['call_id'],'caller_rva':caller_rva}
        if kind==12 and item and item['readable_mask']==7:
            ancestors=[];parent=r['parent_id'];missing_parent=False;seen=set()
            while parent and parent not in seen:
                seen.add(parent);p=by_call.get((generation,parent))
                if not p:missing_parent=True;break
                ancestors.append(p['entry']['kind']);parent=p['parent_id']
            classification='restore_path' if 14 in ancestors or caller_rva==0x69f323 else 'copy_path' if 13 in ancestors else 'allocation_candidate'
            allocations[(generation,item['handle'],item['address'])]=dict(base,handle=item['handle'],address=item['address'],definition=item['definition'],
                classification=classification,ancestor_kinds=ancestors,missing_parent=missing_parent,verified_creation=False)
            allocation_records.append(allocations[(generation,item['handle'],item['address'])])
        elif kind==13 and item and before['source_item']:
            copies.append(dict(base,source_handle=before['source_item']['handle'],destination_handle=item['handle'],
                               source_definition=before['source_item']['definition'],destination_definition=item['definition'],verified_identity=False))
        elif kind==11:
            context_before=before['context'];context_after=after['context'];entry=r.get('returned_entry_candidate');entry_words=None
            if entry:
                entry_words=struct.unpack('<5I',bytes.fromhex(entry['raw_hex']))
            local=all(c['readable']&31==31 and c['local_inventory_matches_this'] for c in (context_before,context_after))
            local=local and all(context_before[k]==context_after[k] for k in ('game_data','player_data','local_inventory','world','actor','item_manager'))
            match=bool(r['return_value'] is not None and 0<=r['return_value']<4096 and after['status_raw']==0 and entry_words and
                       item and item['readable_mask']==7 and entry_words[0]==item['handle'] and entry_words[2]>0 and before['input_raw']==after['input_raw']==item['handle'])
            allocation=allocations.get((generation,item['handle'],item['address'])) if item else None
            adds.append(dict(base,handle=item['handle'] if item else None,definition=item['definition'] if item else None,
                             observed_local_inventory_chain=local,observed_returned_entry_match=match,
                             allocation=allocation,verified_acquisition=False,account_identity='unverified'))
        elif kind==15 and before['item'] and item and before['item']['readable_mask']==item['readable_mask']==7:
            old=before['item'];same=old['handle']==item['handle'] and old['address']==item['address']
            if old['definition']!=item['definition']:
                changes.append(dict(base,handle=item['handle'],same_instance_header=same,before_definition=old['definition'],after_definition=item['definition'],
                                    adjacent_definition= same and item['definition']==old['definition']+1,
                                    attachments_preserved=old['attachment_candidates']==item['attachment_candidates'],verified_upgrade=False))
    unread=[{'process':processes[str(generation)],'range':interval} for generation,packet in last_packets.items() for interval in packet.get('unread_sequence_ranges',[])]
    unknown=[processes[str(generation)] for generation,packet in last_packets.items() if packet.get('tail_end_unknown')]
    read_complete=bool(last_packets) and not gaps and not unavailable and all(packet.get('read_complete',False) for packet in last_packets.values())
    return {'status':'native-lineage-evidence','origins':sorted(origins),'processes':list(processes.values()),'record_count':len(records),
            'allocations':allocation_records,'inventory_adds':adds,'copies':copies,'definition_changes':changes,
            'missing_sequence_ranges':gaps,'incomplete_calls':incomplete,'unavailable_samples':unavailable,
            'read_complete':read_complete,'unread_sequence_ranges':unread,'tail_end_unknown':unknown,
            'verified_semantics':False,'gameplay_ready':False,
            'remaining':'persistent account/session and semantic creation/upgrade confirmation are not supplied by this raw capture'}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--directory',type=Path,required=True);parser.add_argument('--output',type=Path)
    args=parser.parse_args(argv);result=summarize(args.directory)
    if args.output:args.output.write_text(canonical(result),encoding='utf-8')
    print(canonical(result))

if __name__=='__main__':main()
