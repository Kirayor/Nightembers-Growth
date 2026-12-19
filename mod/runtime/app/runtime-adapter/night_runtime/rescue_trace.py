"""Observe existing common-effect pairs on SoloRuntime's sole connection."""
from datetime import datetime,timezone
from .backend import Unavailable,Stale

WATCHED={8831201:'original_state2356_candidate',9600208:'neutral_listener',9600209:'neutral_reset',9600210:'neutral_output'}

def poll(runtime,telemetry,state,*,page_limit=4):
    client=runtime.backend.client
    base=dict(observation_only=True,canonical_events=False,semantic_ready=False,neutral_chain_armed=False,
        captured_at_utc=datetime.now(timezone.utc).isoformat())
    if client is None:
        return [dict(base,kind='rescue-trace-unavailable',reason='solo_has_no_current_client')]
    header=client.effect_trace_bulk(0xffffffffffffffff)
    process=(runtime.info or{}).get('process_started')
    if header['process_started']!=process or not header['epoch']:raise Stale('rescue_trace_process_or_source_unavailable')
    source=(process,header['epoch']);next_state=dict(state);rows=[]
    if next_state.get('source')!=source:
        # Begin a new explicit comparison window. Never silently call old
        # effect history a new rescue or associate it with a new B run.
        next_state.update(source=source,cursor=header['last_sequence'],gap_seen=False,loss_seen=False)
        rows.append(dict(base,kind='rescue-trace-window-start',process_started=source[0],effect_epoch=source[1],
            observing_after_sequence=header['last_sequence'],previous_source=state.get('source')))
    cursor=next_state['cursor'];last=header['last_sequence'];matches=0;gaps=[]
    next_state['loss_seen']=next_state.get('loss_seen',False)or bool(header['lost'])
    if cursor>last:raise Stale('rescue_trace_sequence_rewound')
    snapshot=runtime.backend.snapshot or{};actor=snapshot.get('actor',{})
    address=(snapshot.get('creation_source')or{}).get('actor_address')
    poll_scope=dict(run=telemetry.get('run'),player=telemetry.get('player'),actor_epoch=actor.get('epoch'),
        binding_epoch=actor.get('binding_epoch'),actor_address=address)if telemetry.get('status')=='connected'and actor else None
    for _ in range(page_limit):
        if cursor>=last:break
        page=client.effect_trace_bulk(cursor)
        if(page['process_started'],page['epoch'])!=source:raise Stale('rescue_trace_source_changed_during_page')
        next_state['loss_seen']=next_state['loss_seen']or bool(page['lost'])
        if page['first_sequence']>cursor+1:
            gap=dict(expected=cursor+1,first=page['first_sequence']);gaps.append(gap);cursor=page['first_sequence']-1
            rows.append(dict(base,kind='rescue-trace-gap',process_started=source[0],effect_epoch=source[1],**gap))
        if not page['records']and cursor<last:raise Unavailable('rescue_trace_page_missing')
        for event in page['records']:
            if event['sequence']>last:break
            if event['sequence']!=cursor+1:raise Unavailable('rescue_trace_sequence_gap')
            cursor=event['sequence']
            before=event.get('before',{});after=event.get('after',{})
            ids={before.get('effect_id'),after.get('effect_id')}&WATCHED.keys()
            if event['kind']!=22 or not ids:continue
            completed=event['state']==1 and event['returned_ms']>=event['entered_ms']
            event_actor=after.get('actor')or before.get('actor')
            rows.append(dict(base,kind='rescue-effect-application-observation',process_started=source[0],effect_epoch=source[1],
                watched_effects={str(ident):WATCHED[ident]for ident in sorted(ids)},event=event,
                native_pair_completed=completed,native_call_boolean=bool(event['return_value']&255)if completed else None,
                local_at_capture=bool(before.get('local_actor')or after.get('local_actor')),
                hp_before=before.get('hp')if before.get('hp_status')else None,hp_after=after.get('hp')if after.get('hp_status')else None,
                event_actor_epoch=None,event_run=None,poll_scope=poll_scope,
                actor_address_matches_poll=bool(poll_scope and address and event_actor==address),
                missing=['verified completion and normal/item revival distinction','one-rescue identity and repeated-output rules','stable event-time target account and team authority']))
            matches+=1
        if cursor>=last:break
    next_state['cursor']=cursor;next_state['gap_seen']=next_state.get('gap_seen',False)or bool(gaps)
    rows.append(dict(base,kind='rescue-trace-poll',process_started=source[0],effect_epoch=source[1],read_ms=header['read_ms'],
        active=bool(header['active']),source_lost=bool(header['lost']),first_sequence=header['first_sequence'],
        observed_last_sequence=last,read_through_sequence=cursor,matched_application_records=matches,
        comparison_window_gap=next_state['gap_seen'],source_loss_seen=next_state['loss_seen'],
        drained_observed_window=cursor>=last and not next_state['gap_seen']and not next_state['loss_seen'],poll_scope=poll_scope))
    state.clear();state.update(next_state)
    return rows
