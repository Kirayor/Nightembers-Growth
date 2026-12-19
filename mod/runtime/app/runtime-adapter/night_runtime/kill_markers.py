"""One owned native trigger receipt -> existing equipment/kill events and B.

The compiled native source currently reports semantic_ready=0. General source
qualification cannot be enabled by RPC/profile. Separate pinned sandbox plans
allow a one-shot or same-scope continuous validation. Settlement identity is not
a victim spawn token; neither test qualifies every game context.
"""
import json
from .backend import Unavailable,Stale
from .protocol import canonical


def _growth_owner_at(runtime,run,item,stamp):
    # Match the reducer's ordering. A same-millisecond ownership change
    # has no proven order relative to an incoming native receipt.
    row=runtime.rules.db.execute("""SELECT time_ms,input FROM core_events
        WHERE run=? AND time_ms<=? AND json_extract(input,'$.item')=?
        AND json_extract(input,'$.type') IN ('weapon.acquired','weapon.transferred','weapon.dropped')
        ORDER BY time_ms DESC,COALESCE(sequence,ordinal) DESC,ordinal DESC LIMIT 1""",(run,stamp,item)).fetchone()
    if not row or row[0]==stamp:return None
    fact=json.loads(row[1])
    if fact['type']=='weapon.acquired':return fact['player']
    if fact['type']=='weapon.transferred':return fact['payload']['to_player']
    return None


def project(runtime,items,equipment,creation_epoch,*,allow_partial=False,carried_growth=False,hands_only=False,growth_time=None):
    if len(items)!=6 or len(equipment['handles'])!=6 or [item['handle'] for item in items]!=equipment['handles']:
        raise Unavailable('native_marker_equipment_incomplete')
    run,player=runtime.backend.scope;source=runtime.observed_source;slots=[];unknown=[]
    for slot,raw in enumerate(items):
        if hands_only and slot not in equipment['selected_slots']:
            slots.append(None);continue
        if raw['handle']==0xffffffff:slots.append(None);continue
        if allow_partial and not raw['creation_id'] and not raw['definition']:
            unknown.append(slot);slots.append(None);continue
        token='creation:native:'+str(runtime.info['process_started'])+':'+str(creation_epoch)+':'+str(raw['creation_id'])
        item=runtime.ingress.ids.item_id(run,token) if raw['creation_id'] else None
        if item:
            state=runtime.ingress.ids.item(item)
            owner=state['owner']
            if owner!=player and carried_growth and growth_time is not None:
                if (raw['domain_key'] and raw['domain_uuid']==item[5:] and
                    _growth_owner_at(runtime,run,item,growth_time)==player):
                    owner=player
                else:
                    unknown.append(slot);slots.append(None);continue
            if owner!=player or state['definition']//100!=raw['definition']//100:
                if not allow_partial:raise Stale('native_marker_item_owner_or_family_changed')
                unknown.append(slot);slots.append(None);continue
            if raw['domain_key'] and (raw['domain_key']!=runtime.ingress.ids.native_key(item) or raw['domain_uuid']!=item[5:]):
                if not allow_partial:raise Stale('native_marker_journal_mapping_changed')
                unknown.append(slot);slots.append(None);continue
            version=runtime.store.db.execute('SELECT body FROM meta WHERE key=?',('creation-version:'+run+':'+token,)).fetchone()
            if not version or not 0<raw['native_version']<=int(version[0]):
                if not allow_partial:raise Unavailable('native_marker_creation_not_consumed')
                unknown.append(slot);slots.append(None);continue
            slots.append(item);continue
        receipt=dict(raw,actor=equipment['actor'])
        entry={'receipt':receipt,'metadata':{'custom_id':raw['custom_id']}}
        if not source._outside_reason(receipt,{'process_started':runtime.info['process_started'],'epoch':creation_epoch},entry):
            if not allow_partial:raise Unavailable('native_marker_managed_item_identity_pending:'+str(slot))
            unknown.append(slot)
        slots.append(None)
    selected=equipment['selected_slots']
    if len(selected)!=2 or not 0<=selected[0]<3 or not 3<=selected[1]<6 or any(equipment['selected'][i]!=equipment['handles'][slot] for i,slot in enumerate(selected)):
        raise Unavailable('native_marker_selected_hands_invalid')
    duplicates={item for item in slots if item is not None and slots.count(item)>1}
    if duplicates and not allow_partial:raise Stale('native_marker_duplicate_item')
    for index,item in enumerate(slots):
        if item in duplicates:
            unknown.append(index);slots[index]=None
    if hands_only:
        return {'parry_hands':dict(zip(('left','right'),(slots[i] for i in selected)))}
    if unknown:
        return {'equipment_presence':{item:True for item in slots if item is not None},
            'held_slots':{'left':slots[selected[0]],'right':slots[selected[1]]},'unknown_slots':unknown}
    return {'equipment_slots':slots,'held_slots':{'left':slots[selected[0]],'right':slots[selected[1]]}}


def event_hands(runtime,hands,token,stamp,actor_epoch):
    """Publish only the two confirmed event-time hands, using existing tokens."""
    run,player=runtime.backend.scope
    for hand in ('left','right'):
        old=runtime.rules.state['players'][player]['slots'].get(hand);new=hands[hand]
        if old==new:continue
        for item,held in ((old,False),(new,True)):
            if item is None:continue
            row=runtime.store.db.execute("SELECT token FROM identity WHERE kind='item' AND run=? AND id=?",(run,item)).fetchone()
            if not row:raise Unavailable('native_marker_hand_lineage_unavailable')
            state=runtime.ingress.ids.item(item)
            if state['owner']!=player:raise Stale('native_marker_hand_owner_changed')
            runtime._event({'type':'weapon.equipped','time_ms':stamp,'event_token':token+':hand:'+hand+':'+str(held),
                'item_token':row[0],'expected_item_revision':state['revision'],'actor_epoch':actor_epoch,'payload':{'hand':hand,'held':held}})


class MarkerIngress:
    def __init__(self,runtime):self.r=runtime;self.reason=None

    def consume(self):
        r=self.r;source=r.observed_source;packet=source.marker
        if (getattr(source,'growth',None)or{}).get('enabled'):
            self.reason='independent_native_growth_source_enabled';return
        if not packet or not packet['enabled']:return
        if (packet['process_started'],packet['actor_key'],packet['actor_epoch'])!=(r.info['process_started'],r.backend.snapshot['actor']['key'],r.backend.snapshot['actor']['epoch']):
            self.reason='native_marker_scope_not_ready';return
        prefix='native-marker:'+r.ingress.run+':'+str(packet['process_started'])+':'+str(packet['actor_epoch'])+':'
        cursor_key=prefix+'archived';credit_key=prefix+'credited'
        row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(cursor_key,)).fetchone();cursor=int(row[0]) if row else 0
        for _ in range(16):
            packet=r.backend.client.marker_packet(cursor)
            if (packet['process_started'],packet['actor_key'],packet['actor_epoch'])!=(r.info['process_started'],r.backend.snapshot['actor']['key'],r.backend.snapshot['actor']['epoch']):raise Stale('native_marker_scope_changed')
            if cursor<packet['acknowledged']:raise Unavailable('native_marker_archive_missing')
            for event in packet['records']:
                if event['sequence']!=cursor+1:raise Unavailable('native_marker_history_gap')
                with r.store.transaction():
                    r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(prefix+'event:'+str(event['sequence']),canonical(event)))
                    cursor=event['sequence'];r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(cursor_key,str(cursor)))
            if cursor>packet['acknowledged']:
                status=r.backend.client.marker_acknowledge(process_started=packet['process_started'],actor_epoch=packet['actor_epoch'],expected_ack=packet['acknowledged'],consumed=cursor)
                if status!=1:raise Unavailable('native_marker_archive_ack_pending')
            if cursor>=packet['last_sequence']:break
        else:raise Unavailable('native_marker_backlog_limit')
        test_plan=None
        if not packet['semantic_ready']:
            from .sandbox_marker_test import admission
            test_plan=admission(r,packet,durable=True)
        if packet['lost'] or (not packet['semantic_ready'] and not test_plan):
            self.reason='native_marker_source_lost' if packet['lost'] else 'native_kill_marker_semantics_unverified';return
        row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(credit_key,)).fetchone();credited=int(row[0]) if row else 0
        upper=min(cursor,credited+64)
        if test_plan:
            credited=max(credited,test_plan['start_after_sequence'])
            upper=min(cursor,credited+64)
            if test_plan['version']==1:upper=min(upper,test_plan['start_after_sequence']+test_plan['candidate_limit'])
        for sequence in range(credited+1,upper+1):
            row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+'event:'+str(sequence),)).fetchone()
            if not row:raise Unavailable('native_marker_durable_history_gap')
            event=json.loads(row[0])
            if not event['equipment_valid'] or event['steam_id']!=int(r.account.split(':')[-1]):raise Unavailable('native_marker_event_ownership_unavailable')
            allow_partial=getattr(r.rules,'EQUIPMENT_PRESENCE_VERSION',0)==1
            layout=project(r,event['items'],event['equipment'],event['creation_epoch'],allow_partial=allow_partial)
            if test_plan and test_plan['version']==1 and test_plan['held_item'] not in layout['held_slots'].values():
                raise Unavailable('sandbox_marker_test_target_not_held_at_event')
            token='kill-settlement:native-marker:'+str(packet['process_started'])+':'+str(event['actor_epoch'])+':'+str(event['call_id'])
            stamp=r.native_run.clock(event['returned_ms'])
            if 'equipment_slots' in layout:
                payload={'resources':{},'binding_epoch':event['actor_epoch'],**layout}
            else:
                payload={'resources':{},'binding_epoch':event['actor_epoch'],'equipment_presence':layout['equipment_presence']}
            r._event({'type':'resource.changed','time_ms':stamp,'event_token':token+':equipment','actor_epoch':event['actor_epoch'],'payload':payload})
            if 'equipment_slots' not in layout:event_hands(r,layout['held_slots'],token,stamp,event['actor_epoch'])
            feedback=getattr(r,'growth_feedback',None);before=None
            if feedback:
                try:before=feedback.before()
                except Exception as exc:feedback.latest={'status':'unavailable','reason':str(exc)}
            result=r._event({'type':'enemy.defeated','time_ms':stamp,'event_token':token,'credit':{'native_outcome':'sandbox_test_marker_candidate' if test_plan else 'eligible_kill_trigger',
                'settlement_token':token,'eligible_accounts':[r.account]}})
            r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(credit_key,str(sequence)))
            if feedback:
                try:feedback.after(event,before,result)
                except Exception as exc:feedback.latest={'status':'unavailable','reason':str(exc)}
            credited=sequence
        if test_plan and test_plan['version']==2:
            self.reason='sandbox_marker_continuous_ready' if credited>=cursor else 'sandbox_marker_continuous_catching_up'
        else:
            self.reason=('sandbox_marker_test_candidate_consumed' if credited>=upper and upper>test_plan['start_after_sequence'] else
                'sandbox_marker_test_waiting_next_candidate') if test_plan else None
