"""Decode native state observations; deliberately produces no B rule event."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import struct
import time

from .protocol import Rejected,canonical

def point(raw):
    if len(raw)!=80:raise Rejected('rescue_observation_point_size')
    v=struct.unpack('<2I7QiI4BI',raw)
    if v[0] not in (1,2) or v[1]&~31:raise Rejected('rescue_observation_point_abi')
    result=dict(zip(('actor','world','local_actor','vtable','modules','stats','contributor'),v[2:9]))
    result["actor_handle"]=result.pop("vtable") if v[0]==2 and v[1]&4 else None
    result.update(abi=v[0],readable=v[1],hp=v[9]if v[1]&8 else None,remaining_bits=v[10]if v[1]&1 else None,
        state=v[11]if v[1]&1 else None,tier=v[12]if v[1]&1 else None,flag731=v[13]if v[1]&1 else None,flag732=v[14]if v[1]&1 else None,
        peer_flags_raw=v[15]if v[1]&16 else None)
    return result

def owner_point(context):
    raw=context.get('player_raw_hex') if context else None
    if raw is None:return None
    raw=bytes.fromhex(raw)
    if len(raw)!=128:raise Rejected('rescue_owner_point_size')
    abi,valid,account,actor,handle,world=struct.unpack_from('<II4Q',raw)
    if abi!=1 or valid not in (0,1):raise Rejected('rescue_owner_point_abi')
    if not valid:return None
    if not account or not actor or not handle or not world:raise Rejected('rescue_owner_point_identity')
    return dict(steam_id=account,actor=actor,actor_handle=handle,world=world)

def describe(record):
    if record['entry']['kind']!=29:raise Rejected('rescue_observation_kind')
    before=record['before'].get('rescue');after=record['after'].get('rescue')
    transition='unknown';stable=False;recovered=False;relation='unavailable'
    if record['state']==1 and before and after:
        stable=bool(before['actor'] and before['actor']==after['actor'] and
                    before.get('actor_handle') not in (None,0,0xffffffffffffffff) and
                    before.get('actor_handle')==after.get('actor_handle'))
        if stable and before['state'] is not None and after['state'] is not None:
            transition={(0,1):'downed',(1,2):'revival_started_candidate',
                        (2,0):'revival_state_ended',(1,0):'downed_state_reset'}.get(
                            (before['state'],after['state']),'other_native_state_change')
            recovered=(before['state'],after['state'])==(1,2) and before['hp'] is not None and after['hp'] is not None and after['hp']>0 and after['hp']>before['hp']
            contributor=before['contributor']
            if contributor not in (0,0xffffffffffffffff) and contributor==after['contributor']:
                relation='same_actor' if contributor==before['actor_handle'] else 'different_actor'
    local=bool(stable and before['readable']&after['readable']&2 and before['world'] and
               before['world']==after['world'] and before['local_actor']==after['local_actor']==before['actor'])
    owners=[owner_point(record[phase].get('context')) for phase in ('before','after')]
    owner=owners[0]
    owner_matches=bool(local and owner and owner==owners[1] and
        all(owner[key]==before[key]==after[key] for key in ('actor','actor_handle','world')))
    return dict(sequence=record['sequence'],call_id=record['call_id'],entered_ms=record['entry']['monotonic_ms'],returned_ms=record['return_ms'],
        observation=transition,before=before,after=after,stable_actor=stable,local_recipient=local,
        native_hp_recovery=recovered,contributor_relation=relation,
        recipient_account='account:steam:'+str(owner['steam_id']) if owner_matches else None,canonical_event=None,completion_ready=False,
        missing=['gameplay coverage of native revival including special-event automatic revival','verified team membership for recipient','one verified team authority and live source integration'])

def poll_runtime(runtime, state, *, page_limit=4):
    """Read revival pairs on the growth connection; never submit rule events.

    A new process starts at its current tail. Records carry capture-time owner
    identity, but are deliberately not assigned the polling-time run identity.
    """
    from .backend import Stale, Unavailable
    client = runtime.backend.client
    process = (runtime.info or {}).get('process_started')
    if client is None or not process:
        raise Unavailable('revival_trace_no_current_process')
    if not 1 <= page_limit <= 32:
        raise ValueError('revival_trace_page_limit')
    base = dict(observation_only=True, canonical_events=False, completion_ready=False,
                process_started=process)
    client.lineage_results(0xffffffffffffffff)
    header = client.lineage_capture_status
    last = header['last_sequence']
    if state.get('process_started') != process:
        state.clear()
        state.update(process_started=process, cursor=last, gap_seen=False)
        return [dict(base, kind='revival-trace-window-start', observing_after_sequence=last)]
    cursor = state['cursor']
    if cursor > last:
        raise Stale('revival_trace_sequence_rewound')
    rows = []
    gap_seen = state['gap_seen']
    for _ in range(page_limit):
        if cursor >= last:
            break
        records = client.lineage_results(cursor)
        page = client.lineage_capture_status
        if page['first_sequence'] > cursor + 1:
            rows.append(dict(base, kind='source_loss', expected=cursor + 1, first=page['first_sequence']))
            gap_seen = True
            cursor = page['first_sequence'] - 1
        if not records and cursor < last:
            raise Unavailable('revival_trace_page_missing')
        for record in records:
            if record['sequence'] > last:
                break
            if record['sequence'] != cursor + 1:
                raise Unavailable('revival_trace_sequence_gap')
            cursor = record['sequence']
            if record['entry']['kind'] == 29:
                rows.append(dict(base, kind='native_observation', description=describe(record), raw=record))
    rows.append(dict(base, kind='revival-trace-poll', read_through_sequence=cursor,
                     observed_last_sequence=last, gap_seen=gap_seen,
                     tracking=bool(header['tracking'])))
    state.update(cursor=cursor, gap_seen=gap_seen)
    return rows


def main():
    p=argparse.ArgumentParser(description='Read a separately staged rescue observation host; never submits gameplay events or actions')
    p.add_argument('--pipe',required=True);p.add_argument('--expected-server-pid',type=int,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--seconds',type=int,default=180);a=p.parse_args()
    if not 1<=a.seconds<=900 or a.expected_server_pid<=0:p.error('seconds must be 1..900 and server pid positive')
    from .native_pipe import PipeClient
    after=0;deadline=time.monotonic()+a.seconds
    with closing(PipeClient(a.pipe,expected_server_pid=a.expected_server_pid))as client,a.output.open('x',encoding='utf-8')as output:
        def save(value):output.write(canonical(value)+'\n');output.flush()
        bootstrap=client.bootstrap();save(dict(kind='source',pipe=a.pipe,expected_server_pid=a.expected_server_pid,bootstrap=bootstrap,completion_ready=False))
        while time.monotonic()<deadline:
            records=client.lineage_results(after);status=client.lineage_capture_status
            if status['first_sequence']>after+1:save(dict(kind='source_loss',expected=after+1,first=status['first_sequence'],completion_ready=False))
            for record in records:
                if record['entry']['kind']!=29:raise Rejected('use_the_separate_rescue_observation_host')
                save(dict(kind='native_observation',description=describe(record),raw=record));after=record['sequence']
            if not status['tracking'] and after>=status['last_sequence']:break
            if after<status['last_sequence']:continue
            time.sleep(.05)
        save(dict(kind='finished',last_sequence=after,status=client.capture_status(),completion_ready=False))
    print(json.dumps({'output':str(a.output.resolve()),'last_sequence':after,'canonical_events':0}))

if __name__=='__main__':main()
