"""Native UID receipts reconnect a new instance to B's stored item identity."""
import json
from .backend import Unavailable,Stale
from .protocol import canonical

ITEM_FAILURES=frozenset(('native_transfer_identity_changed','native_transfer_drop_owner_changed',
    'native_transfer_stored_draw_unavailable','native_transfer_original_creation_changed',
    'native_transfer_drop_identity_not_archived','native_transfer_reacquisition_mismatch',
    'ambiguous_native_transfer_drop','transfer_item_predecessor_pending'))

class TransferIngress:
    def __init__(self,runtime):self.r=runtime;self.reason=None

    def consume(self):
        r=self.r;packet=getattr(r.observed_source,'transfer',None)
        if not packet or not packet.get('enabled'):return False
        actor=r.backend.snapshot['actor'];scope=(r.info['process_started'],actor['key'],actor['epoch'],int(r.account.split(':')[-1]))
        if tuple(packet[k]for k in ('process_started','actor_key','actor_epoch','steam_id'))!=scope or not packet['ready'] or packet['lost']:
            self.reason='native_transfer_scope_unavailable';return False
        return self._consume(packet,scope,previous=False)

    def consume_previous(self,packet):
        """Called only after the old run/process/owner mapping is verified."""
        r=self.r;scope=(r.info['process_started'],packet['actor_key'],packet['actor_epoch'],int(r.account.split(':')[-1]))
        if tuple(packet[k]for k in ('process_started','actor_key','actor_epoch','steam_id'))!=scope:
            raise Stale('previous_native_transfer_scope_changed')
        return self._consume(packet,scope,previous=True)

    def _consume(self,packet,scope,*,previous):
        r=self.r;prefix='native-transfer:'+r.ingress.run+':'+str(scope[0])+':'+str(packet['source_epoch'])+':'+str(scope[2])+':'
        def number(k):
            row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+k,)).fetchone();return int(row[0])if row else 0
        cursor=number('archived');credited=number('credited');changed=False
        if not 0<=credited<=cursor<=packet['last_sequence']:raise Stale('native_transfer_archive_cursor_changed')
        if cursor<packet['acknowledged']:
            # v26/v27 may already have ACKed old raw receipts into this archive.
            # Recover those exact bytes rather than inventing replacement events.
            paused='paused-native-source:transfer:'+r.ingress.run+':'+':'.join(map(str,(scope[0],scope[1],scope[2],packet['source_epoch'])))+':'
            for sequence in range(cursor+1,packet['acknowledged']+1):
                row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(paused+str(sequence),)).fetchone()if previous else None
                if not row:raise Unavailable('native_transfer_archive_missing')
                saved=json.loads(row[0])
                if saved.get('source')!=dict(process_started=scope[0],actor_key=scope[1],actor_epoch=scope[2],source_epoch=packet['source_epoch']) or saved.get('disposition')!='archived-without-new-binding-credit-or-action':
                    raise Stale('previous_native_transfer_archive_changed')
                self._archive(prefix,saved['event'],sequence,scope);cursor=sequence
        for _ in range(128):
            page=r.backend.client.transfer_packet(cursor)
            if (page['process_started'],page['source_epoch'],page['actor_key'],page['actor_epoch'],page['steam_id'])!=(scope[0],packet['source_epoch'],scope[1],scope[2],scope[3])or not page['enabled']or(not previous and not page['ready'])or page['lost']!=packet['lost']:raise Stale('native_transfer_source_changed')
            if previous and page['last_sequence']!=packet['last_sequence']:raise Stale('previous_native_transfer_history_changed')
            if cursor<page['acknowledged']:raise Unavailable('native_transfer_archive_missing')
            for event in page['records']:
                self._archive(prefix,event,cursor+1,scope);cursor=event['sequence']
            if cursor>=page['last_sequence']:break
        else:raise Unavailable('native_transfer_backlog_limit')
        # Archive and ACK the contiguous, verified source independently of an
        # individual item's missing identity. Never skip a scope or journal gap.
        pending_prefix=prefix+'pending:'
        pending={int(key[len(pending_prefix):]) for (key,) in r.store.db.execute(
            'SELECT key FROM meta WHERE key GLOB ?', (pending_prefix+'*',))}
        blocked=set()
        for sequence in sorted(pending.union(range(credited+1,cursor+1))):
            row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+'event:'+str(sequence),)).fetchone()
            if not row:raise Unavailable('native_transfer_archive_gap')
            event=json.loads(row[0])
            self._validate(event,sequence,scope)
            item=event['old_item']['domain_uuid']
            reason=None
            try:
                if item in blocked:raise Unavailable('transfer_item_predecessor_pending')
                changed=self._apply_record(event,scope,packet['source_epoch'],previous) or changed
            except (Unavailable,Stale) as exc:
                if str(exc) not in ITEM_FAILURES:raise
                reason=str(exc)
                blocked.add(item)
            key=pending_prefix+str(sequence)
            pickup=event['new_item'] if event['kind']==2 else None
            guard=None
            if pickup:
                guard='transfer-pending:'+r.ingress.run+':creation:native:'+':'.join(map(str,(
                    scope[0],event['creation_epoch'],pickup['creation_id'])))
            if sequence in pending and reason:continue
            with r.store.transaction():
                if reason:
                    r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,reason))
                    if guard:r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(guard,key))
                else:
                    r.store.db.execute('DELETE FROM meta WHERE key=?',(key,))
                    if guard:r.store.db.execute('DELETE FROM meta WHERE key=? AND body=?',(guard,key))
                if sequence>credited:r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(prefix+'credited',str(sequence)))
            if reason and guard:changed=True
        # Each observed pickup was linked before advancing credited. A drop
        # still on the ground has no pickup to acknowledge.
        if cursor>page['acknowledged']:
            status=r.backend.client.transfer_acknowledge(process_started=scope[0],source_epoch=page['source_epoch'],actor_epoch=scope[2],expected_ack=page['acknowledged'],consumed=cursor)
            if status!=1:raise Unavailable('native_transfer_archive_ack_pending')
        self.reason='transfer_item_pending' if blocked else None;return changed

    def _apply_record(self,event,scope,source_epoch,previous):
        r=self.r;ids=r.ingress.ids;run=r.ingress.run;player=r.ingress.players[r.account]
        old=event['old_item'];item='item:'+old['domain_uuid'];state=ids.item(item)
        if not state or ids.native_key(item)!=old['domain_key']:raise Stale('native_transfer_identity_changed')
        token='transfer:native:'+str(scope[0])+':'+str(source_epoch)+':'+str(event['uid'])+':'+str(event['scope_id'])
        identity_key='native-uid-identity:'+run+':'+token;identity=r.store.db.execute('SELECT body FROM meta WHERE key=?',(identity_key,)).fetchone()
        if event['kind']==1:
            old_token='creation:native:'+str(scope[0])+':'+str(event['creation_epoch'])+':'+str(old['creation_id'])
            if ids.item_id(run,old_token)!=item:raise Stale('native_transfer_original_creation_changed')
            if identity:saved=json.loads(identity[0])
            else:
                if state.get('owner')!=player:raise Stale('native_transfer_drop_owner_changed')
                view=r.rules.snapshot(run,player);weapon=next((w for w in view.get('weapons',[])if w['item']==item),None)
                if not weapon:raise Unavailable('native_transfer_stored_draw_unavailable')
                current=r.rules.state['weapons'][item]
                saved=dict(item=item,weapon=weapon,pickup_event=current.get('pickup_event'),inherited=current.get('pickup_inherited',0),
                           growth_floor=dict(current.get('growth_floor',{})),expected_revision=state['revision'],old_item=old,payload_hex=event['payload_hex'])
                r.store.db.execute('INSERT INTO meta VALUES(?,?)',(identity_key,canonical(saved)))
            fact={'type':'weapon.dropped','event_token':token+':dropped','item_token':old_token,'time_ms':r.native_run.clock(event['occurred_ms']),
                'actor_epoch':scope[2],'expected_item_revision':saved['expected_revision'],'payload':{}}
            if previous:self._previous_drop(fact)
            else:
                shared=getattr(r,'shared_loop',None)
                if shared:shared.native_drop=dict(kind='drop',process_started=scope[0],source_epoch=source_epoch,record=event)
                try:r._event(fact)
                finally:
                    if shared:shared.native_drop=None
            ids.link_transfer_token(item,run,token,run+':'+token+':dropped',evidence='verified_hook')
        else:
            if not identity:
                token,identity=self._earlier_drop(run,scope[0],event)
            if not identity:raise Unavailable('native_transfer_drop_identity_not_archived')
            saved=json.loads(identity[0]);new=event['new_item']
            if saved['item']!=item or saved['old_item']!=old or saved['payload_hex']!=event['payload_hex'] or new['domain_key']!=old['domain_key']or new['domain_uuid']!=old['domain_uuid']or new['definition']!=old['definition']or new['attachments']!=old['attachments']:
                raise Stale('native_transfer_reacquisition_mismatch')
            new_token='creation:native:'+str(scope[0])+':'+str(event['creation_epoch'])+':'+str(new['creation_id'])
            proof_key='native-uid-alias:'+run+':'+new_token;proof=dict(item=item,transfer_token=token,event=event,identity=saved)
            with r.store.transaction():
                ids.link_transfer_creation(item,run,new_token,token,run+':'+token+':picked',evidence='verified_hook')
                prior=r.store.db.execute('SELECT body FROM meta WHERE key=?',(proof_key,)).fetchone()
                if prior and prior[0]!=canonical(proof):raise Stale('native_transfer_alias_proof_changed')
                r.store.db.execute('INSERT OR IGNORE INTO meta VALUES(?,?)',(proof_key,canonical(proof)))
            return True
        return False

    def _earlier_drop(self,run,process,event):
        prefix='native-uid-identity:'+run+':'
        pattern=prefix+'transfer:native:'+str(process)+':%:'+str(event['uid'])+':'+str(event['scope_id'])
        matches=self.r.store.db.execute('SELECT key,body FROM meta WHERE key LIKE ?', (pattern,)).fetchall()
        if len(matches)>1:raise Stale('ambiguous_native_transfer_drop')
        if not matches:return None,None
        key,body=matches[0]
        return key[len(prefix):],(body,)

    def _validate(self,event,sequence,scope):
        if event['sequence']!=sequence:raise Unavailable('native_transfer_sequence_gap')
        if tuple(event[k]for k in ('actor_key','actor_epoch','steam_id'))!=scope[1:]or event['kind']not in(1,2):
            raise Stale('native_transfer_identity_changed')

    def _archive(self,prefix,event,sequence,scope):
        self._validate(event,sequence,scope);r=self.r;key=prefix+'event:'+str(sequence);body=canonical(event)
        with r.store.transaction():
            old=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
            if old and old[0]!=body:raise Stale('native_transfer_archive_collision')
            r.store.db.execute('INSERT OR IGNORE INTO meta VALUES(?,?)',(key,body))
            r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(prefix+'archived',str(sequence)))

    def _previous_drop(self,fact):
        r=self.r;hooks=r.ingress.verified_hooks;events=r.backend.game_events
        # NativeRunIngress has just reset the current manifest. The historical
        # receipt grants only this verified drop, never general current actions.
        r.ingress.verified_hooks=hooks|{'weapon.dropped'};r.backend.game_events=events|{'weapon.dropped'}
        try:
            event=r.ingress.event('weapon.dropped',r.account,{},evidence='verified_hook',
                **{k:fact[k]for k in ('time_ms','event_token','item_token','actor_epoch','expected_item_revision')})
            r.bridge.handle_event(event,defer_dispatch=True)
        finally:r.ingress.verified_hooks=hooks;r.backend.game_events=events

def payload_for(source,rec,entry,q,stream):
    r=source.r;token='creation:native:'+str(stream['process_started'])+':'+str(stream['epoch'])+':'+str(rec['creation_id'])
    row=r.store.db.execute('SELECT body FROM meta WHERE key=?',('native-uid-alias:'+r.ingress.run+':'+token,)).fetchone()
    if not row:return None
    # The UID proof describes initial reacquisition, not every later version.
    # Upgrades use the existing receipt's previous-definition/version guards.
    if rec['kind']!=1:return None
    proof=json.loads(row[0]);item=proof['item'];new=proof['event']['new_item'];saved=proof['identity']['weapon']
    if (not entry or not q or rec['kind']!=1 or r.ingress.ids.item_id(r.ingress.run,token)!=item or
        rec['domain_uuid']!=item[5:] or rec['domain_key']!=r.ingress.ids.native_key(item)or
        any(rec[k]!=new[k]for k in ('creation_id','native_version','definition','attachments'))):
        # _facts queues Unavailable per creation ID and continues independent items.
        raise Unavailable('native_uid_creation_fact_changed')
    if not entry['metadata']['status']or not q['after']['status']or q['after']['rarity']!=saved['quality']or rec['definition']!=saved['definition']:
        raise Unavailable('native_uid_loaded_identity_unavailable')
    from .observed_solo import weapon_fields
    caps=source.resolve_capabilities(weapon_fields(entry['metadata']))
    r.rules.snapshot(r.ingress.run,r.ingress.players[r.account])
    canonical_weapon=r.rules.state['weapons'].get(item,{})
    if (canonical_weapon.get('generation')or{}).get('source')=='reward-armament':
        from .observed_solo import loaded_capabilities
        caps=loaded_capabilities(source,rec,entry,stream)
    if not isinstance(caps,dict)or not isinstance(caps.get('capabilities'),list)or not isinstance(caps.get('actions'),dict):
        raise Unavailable('native_uid_capabilities_unavailable')
    return dict(definition=saved['definition'],quality=saved['quality'],affix=saved['affix'],affix_quality=saved['affix_quality'],capabilities=caps)
