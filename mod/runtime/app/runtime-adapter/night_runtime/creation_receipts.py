"""Native creation history -> existing HookIngress/GameplayCore.

RPC17 proves process-local allocation/add/definition history, not session,
account, quality or affix semantics. Those still require the resident semantic
provider's independently verified, receipt-specific facts. No default facts or
quality inference from a definition delta exist here.
"""
import json
from .backend import Unavailable,Stale
from .protocol import Rejected,canonical


class CreationIngress:
    def __init__(self,runtime):self.runtime=runtime

    def _completion_key(self,receipt,packet):
        return 'creation-complete:'+self.runtime.ingress.run+':'+str(packet['process_started'])+':'+str(packet['epoch'])+':'+str(receipt['sequence'])

    @staticmethod
    def _receipt_identity(receipt):
        return canonical({key:receipt[key] for key in ('sequence','creation_id','native_version','kind','definition','before_definition','occurred_ms')}|
            {'attachments':receipt.get('attachments')})

    def saved_fact(self,receipt,packet):
        marker='creation-event:'+self.runtime.ingress.run+':'+str(packet['process_started'])+':'+str(packet['epoch'])+':'+str(receipt['sequence'])
        original=self.runtime.store.db.execute('SELECT body FROM meta WHERE key=?',(marker+':receipt',)).fetchone()
        if not original:return None
        if original[0]!=self._receipt_identity(receipt):raise Rejected('creation_planned_receipt_changed')
        row=self.runtime.store.db.execute('SELECT body FROM meta WHERE key=?',(marker,)).fetchone()
        if not row:raise Rejected('creation_receipt_plan_missing')
        return json.loads(row[0])

    def completed(self,receipt,packet):
        row=self.runtime.store.db.execute('SELECT body FROM meta WHERE key=?',(self._completion_key(receipt,packet),)).fetchone()
        if row and row[0]!=self._receipt_identity(receipt):raise Rejected('creation_completed_receipt_changed')
        return row is not None

    def retired_unadmitted(self,receipt,packet):
        # INVALID/CHANGED is the native ledger's terminal incarnation decision,
        # unlike pending/stale phase observations or source/capacity loss.
        if (receipt['state'],receipt['reason'])!=(2,2):return False
        if any(receipt.get(k) for k in ('mapped','domain_key','domain_revision','domain_uuid')):return False
        token='creation:native:'+str(packet['process_started'])+':'+str(packet['epoch'])+':'+str(receipt['creation_id'])
        if self.runtime.ingress.ids.item_id(self.runtime.ingress.run,token):return False
        marker='creation-event:'+self.runtime.ingress.run+':'+str(packet['process_started'])+':'+str(packet['epoch'])+':'+str(receipt['sequence'])
        return not self.runtime.store.db.execute('SELECT 1 FROM meta WHERE key IN (?,?)',(marker,marker+':receipt')).fetchone()

    def _write_progress(self,receipt,packet,cursor_key,cursor):
        # Called within a local transaction, only after the existing event or
        # verified exclusion has committed. ACK still covers a contiguous prefix.
        key=self._completion_key(receipt,packet)
        if receipt['sequence']==cursor+1:
            self.runtime.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(cursor_key,str(receipt['sequence'])))
            self.runtime.store.db.execute('DELETE FROM meta WHERE key=?',(key,))
            return receipt['sequence']
        encoded=self._receipt_identity(receipt)
        row=self.runtime.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
        if row and row[0]!=encoded:raise Rejected('creation_completed_receipt_changed')
        self.runtime.store.db.execute('INSERT OR IGNORE INTO meta VALUES(?,?)',(key,encoded))
        return cursor

    def _event_time(self,receipt):
        stamp=receipt.get('occurred_ms');managed=getattr(getattr(self.runtime,'native_run',None),'scope',None)
        if type(stamp) is not int or stamp<0:raise Unavailable('native_creation_run_time_unavailable')
        if managed:
            cutoff=managed.get('creation_start_ms')
            if cutoff is not None and cutoff<=stamp<managed['clock_origin_ms']:stamp=managed['clock_origin_ms']
            stamp=self.runtime.native_run.clock(stamp)
        return stamp

    def consume(self,snapshot):
        r=self.runtime;client=r.backend.client
        try:packet=client.creation_receipts()
        except Unavailable:return
        if not packet['epoch'] or not packet['source_active']:return
        if packet['process_started']!=r.info['process_started']:raise Stale('creation_source_process_changed')
        if packet['capacity_lost']:raise Unavailable('creation_receipt_capacity_lost')
        # This optional interface is deliberately unresolved in the game host.
        # It cannot be supplied through RPC18 or an external JSON event input.
        authority=snapshot.get('creation_source')
        if not authority:
            r.diagnostics.append({'reason':'native_creation_session_quality_authority_unavailable','epoch':packet['epoch']});return
        if (authority.get('epoch'),authority.get('process_started'))!=(packet['epoch'],packet['process_started']):
            raise Stale('creation_semantic_authority_epoch_changed')
        if any(authority.get(name)!=snapshot['session'][name] for name in ('session_token','party_token','account')) or authority.get('scene')!=snapshot['scene']:
            raise Stale('creation_semantic_session_scope_changed')
        key='creation-cursor:'+r.ingress.run+':'+str(packet['process_started'])+':'+str(packet['epoch'])
        saved=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone();cursor=int(saved[0]) if saved else 0
        managed=r.native_run.scope if getattr(r,'native_run',None) else None
        stream=None;reader=getattr(client,'creation_stream',None)
        if reader:
            try:stream=reader()
            except Unavailable:pass
        if stream:
            if (stream['process_started'],stream['epoch'])!=(packet['process_started'],packet['epoch']):raise Stale('creation_stream_source_changed')
            if not saved and managed and managed.get('fresh_call_id') and stream['fresh_call_id']==managed['fresh_call_id']:
                cursor=stream['fresh_floor']-1
                r.store.db.execute('INSERT INTO meta VALUES(?,?)',(key,str(cursor)))
        if cursor<packet['first_sequence']-1:raise Unavailable('creation_receipt_history_gap')
        prefix=None;prefix_key=key+':prefix'
        if managed and managed.get('creation_start_ms') is not None:
            if (managed.get('process_started'),managed.get('epoch'))!=(packet['process_started'],packet['epoch']):raise Stale('creation_run_source_changed')
            cutoff=managed['creation_start_ms']
            if type(cutoff) is not int or not 0<=cutoff<=managed['clock_origin_ms']:raise Rejected('creation_run_boundary_invalid')
            row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix_key,)).fetchone()
            prefix=json.loads(row[0]) if row else {'cutoff_ms':cutoff,'through':0 if cursor==0 else -1}
            if prefix['cutoff_ms']!=cutoff:raise Stale('creation_run_boundary_changed')
        facts=authority.get('facts')
        if not isinstance(facts,list):raise Unavailable('native_creation_quality_facts_unavailable')
        by_sequence={}
        for fact in facts:
            seq=fact.get('sequence')
            if type(seq) is not int or seq in by_sequence:raise Rejected('creation_semantic_fact_sequence_invalid')
            by_sequence[seq]=fact
        last=packet['last_sequence'];scanned=cursor;blocked=set();pending_times=[]
        try:
            for _ in range(32):
                packet=client.creation_receipts(scanned)
                try:sources=client.creation_sources(scanned)
                except Unavailable:sources=None
                if (packet['epoch'],packet['process_started'])!=(authority['epoch'],authority['process_started']):raise Stale('creation_source_epoch_changed')
                if not packet['source_active'] or packet['capacity_lost']:raise Unavailable('creation_source_unavailable')
                if cursor<packet['first_sequence']-1:raise Unavailable('creation_receipt_history_gap')
                for receipt in packet['records']:
                    if receipt['sequence']>last:break
                    if receipt['sequence']!=scanned+1:raise Rejected('creation_receipt_sequence_gap')
                    scanned=receipt['sequence']
                    if self.completed(receipt,packet):
                        if receipt['sequence']==cursor+1:
                            with r.store.transaction():cursor=self._write_progress(receipt,packet,key,cursor)
                        continue
                    stamp=receipt.get('occurred_ms')
                    if (prefix and receipt['sequence']==cursor+1 and prefix['through']==cursor and type(stamp) is int and
                        0<stamp<prefix['cutoff_ms'] and stamp<=packet['uptime_ms']):
                        # Only the contiguous retained prefix proven to predate
                        # this accepted fresh start can be excluded. Current-run
                        # gaps and invalid records below remain blocking errors.
                        cursor=receipt['sequence'];prefix=dict(prefix,through=cursor)
                        with r.store.transaction():
                            r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,str(cursor)))
                            r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(prefix_key,canonical(prefix)))
                        continue
                    fact=by_sequence.get(receipt['sequence'])
                    token='creation:native:'+':'.join(map(str,(packet['process_started'],packet['epoch'],receipt['creation_id'])))
                    guard='transfer-pending:'+r.ingress.run+':'+token
                    if r.store.db.execute('SELECT 1 FROM meta WHERE key=?',(guard,)).fetchone():
                        fact={'disposition':'pending','reason':'transfer_item_pending'}
                    if receipt['creation_id'] in blocked:
                        pending_times.append(self._event_time(receipt))
                        r.diagnostics.append({'reason':'creation_predecessor_pending','sequence':receipt['sequence'],'creation_id':receipt['creation_id']})
                        continue
                    if fact and fact.get('disposition') in ('outside_fixed_samples','retired_unadmitted'):
                        cursor=self._exclude(receipt,fact,packet,key,cursor)
                        continue
                    if fact and fact.get('disposition')=='pending':
                        r.diagnostics.append({'reason':fact['reason'],'sequence':receipt['sequence'],'creation_id':receipt['creation_id']})
                        if not managed:
                            self._renew_agreements(packet);return
                        blocked.add(receipt['creation_id']);pending_times.append(self._event_time(receipt));continue
                    if receipt['state']!=1 or receipt['reason'] or not 0<=packet['uptime_ms']-receipt['checked_ms']<2500:
                        raise Unavailable('creation_receipt_not_current_in_admitted_phase')
                    if not fact:raise Unavailable('native_creation_quality_fact_unavailable')
                    token='creation:native:'+str(packet['process_started'])+':'+str(packet['epoch'])+':'+str(receipt['creation_id'])
                    if managed and receipt['kind']==2 and not r.ingress.ids.item_id(r.ingress.run,token):
                        # A loaded saved weapon may be upgraded before its old
                        # identity is recovered. Keep its receipt pending, while
                        # later independent acquisitions use their own lineage.
                        blocked.add(receipt['creation_id']);pending_times.append(self._event_time(receipt))
                        r.diagnostics.append({'reason':'creation_upgrade_identity_pending','sequence':receipt['sequence'],'creation_id':receipt['creation_id']})
                        continue
                    if pending_times and self._event_time(receipt)<=max(pending_times):
                        # B's optional sequence is not a cross-source total order.
                        # Keep equal/earlier canonical milliseconds in source order.
                        blocked.add(receipt['creation_id']);pending_times.append(self._event_time(receipt))
                        r.diagnostics.append({'reason':'creation_pending_time_order','sequence':receipt['sequence'],'creation_id':receipt['creation_id']})
                        continue
                    self._event(receipt,fact,packet,authority,sources)
                    if receipt['sequence']==cursor+1:
                        # Preserve the existing single autocommit watermark write;
                        # there is no out-of-order completion to remove here.
                        r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,str(receipt['sequence'])))
                        cursor=receipt['sequence']
                    else:
                        with r.store.transaction():cursor=self._write_progress(receipt,packet,key,cursor)
                if scanned>=last:break
                if not packet['records']:raise Unavailable('creation_receipt_page_missing')
            else:raise Unavailable('creation_receipt_backlog_exceeds_step')
            # Reissue after a service restart or a delayed phase. A queued agreement
            # is not a bind/ack; RPC17 must independently show the confirmed mapping.
            self._renew_agreements(packet)
        finally:
            if (stream and (packet['process_started'],packet['epoch'])==(stream['process_started'],stream['epoch'])
                and not r.store.db.in_transaction):
                # A dispatched event may have committed while its cursor write
                # failed. Only an autocommit read of the durable watermark can
                # authorize reclamation; the local loop cursor cannot.
                committed=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
                if committed is not None:
                    consumed=int(committed[0])
                    if not stream['acknowledged']<=consumed<=packet['last_sequence']:raise Unavailable('native_creation_committed_cursor_invalid')
                    status=client.creation_ack(process_started=stream['process_started'],epoch=stream['epoch'],expected_ack=stream['acknowledged'],consumed=consumed)
                    if status not in (1,2):raise Unavailable('native_creation_cursor_ack_not_accepted')

    def _exclude(self,receipt,fact,packet,cursor_key,cursor):
        r=self.runtime;source=getattr(r,'observed_source',None)
        if not getattr(r,'source_only',False) or not source or source.exclusions.get(receipt['sequence'])!=fact:
            raise Rejected('creation_exclusion_requires_internal_native_classification')
        if any(fact.get(key)!=receipt[key] for key in ('sequence','creation_id','native_version','definition','before_definition','attachments')):
            raise Rejected('creation_exclusion_receipt_mismatch')
        if fact.get('disposition')=='retired_unadmitted':
            if not self.retired_unadmitted(receipt,packet) or any(e['receipt']['creation_id']==receipt['creation_id'] for e in source.entries):
                raise Unavailable('creation_retirement_not_proven')
        token='creation:native:'+str(packet['process_started'])+':'+str(packet['epoch'])+':'+str(receipt['creation_id'])
        if receipt.get('domain_key') or receipt.get('domain_uuid') or r.ingress.ids.item_id(r.ingress.run,token):
            raise Unavailable('managed_creation_cannot_be_excluded')
        key='creation-excluded:'+r.ingress.run+':'+str(packet['process_started'])+':'+str(packet['epoch'])+':'+str(receipt['sequence'])
        encoded=canonical(fact)
        with r.store.transaction():
            prior=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
            if prior and prior[0]!=encoded:raise Rejected('creation_exclusion_decision_collision')
            r.store.db.execute('INSERT OR IGNORE INTO meta VALUES(?,?)',(key,encoded))
            cursor=self._write_progress(receipt,packet,cursor_key,cursor)
        return cursor

    def _event(self,receipt,fact,packet,authority,sources):
        r=self.runtime;ids=r.ingress.ids
        managed=r.native_run.scope if getattr(r,'native_run',None) else None
        if managed:
            fact=dict(fact,time_ms=self._event_time(receipt))
        for name in ('creation_id','native_version','definition','before_definition'):
            if type(fact.get(name)) is not int or fact[name]!=receipt[name]:raise Rejected('creation_semantic_receipt_mismatch')
        if type(authority.get('actor_address')) is not int or authority['actor_address']!=receipt['actor']:
            raise Rejected('creation_native_actor_changed')
        payload=fact.get('payload')
        if not isinstance(payload,dict) or payload.get('definition')!=receipt['definition']:
            raise Unavailable('native_creation_definition_quality_unavailable')
        payload=dict(payload)
        # Only the matching native reward ticket may authorize the direct-gold
        # route; semantic source facts cannot assert this exception themselves.
        payload.pop('upgrade_route',None);payload.pop('reward_command',None)
        if sources and sources['profile_valid']:
            if (sources['epoch'],sources['process_started'],sources['actor'])!=(packet['epoch'],packet['process_started'],receipt['actor']):
                raise Stale('native_provider_source_scope_changed')
            if not sources['phase_current'] or not 0<=sources['read_ms']-sources['uptime_ms']<2500:
                raise Unavailable('native_provider_phase_expired')
            if r.backend.origin=='game' and (not sources['account_status'] or r.account!='account:steam:'+str(sources['steam_id'])):
                raise Unavailable('native_steam_account_binding_unavailable')
            observed=next((v for v in sources['records'] if v['sequence']==receipt['sequence']),None)
            if not observed or observed['creation_id']!=receipt['creation_id'] or observed['native_version']!=receipt['native_version'] or not 0<=sources['read_ms']-observed['checked_ms']<2500:
                raise Unavailable('native_quality_receipt_unavailable')
            for side,key in (('after','quality' if receipt['kind']==1 else 'to_quality'),('before','from_quality')):
                if side=='before' and receipt['kind']==1:continue
                q=observed[side];definition=receipt['definition'] if side=='after' else receipt['before_definition']
                if not q['status'] or q['definition']!=definition:raise Unavailable('native_loaded_param_quality_unavailable')
                if key in payload and payload[key]!=q['rarity']:raise Rejected('semantic_quality_disagrees_with_loaded_param')
                payload[key]=q['rarity']
        elif r.backend.origin=='game':raise Unavailable('native_loaded_param_provider_unavailable')
        token='creation:native:'+str(packet['process_started'])+':'+str(packet['epoch'])+':'+str(receipt['creation_id'])
        kind='weapon.acquired' if receipt['kind']==1 else 'weapon.upgraded'
        if kind not in r.ingress.verified_hooks:raise Unavailable('verified_event_hook_unavailable')
        required=r.bridge.contract.spec['event']['types'][kind]
        if any(name not in payload for name in required):raise Unavailable('native_creation_quality_fact_unavailable')
        # Pure B preflight, before creating an adapter plan or domain identity.
        from gameplay_core import quality,affix_quality,upgrade_transition
        if receipt['kind']==1:
            quality(payload['quality'])
            if 'affix_quality' not in payload:raise Unavailable('native_creation_affix_quality_unavailable')
            affix_quality(payload['affix_quality'])
        else:upgrade_transition(payload['from_quality'],payload['to_quality'],payload.get('upgrade_route'))
        if receipt['kind']==1 and receipt['native_version']!=1:raise Rejected('creation_initial_version_invalid')
        item=ids.item_id(r.ingress.run,token);current=ids.item(item) if item else {}
        if receipt['domain_key'] and (not item or receipt['domain_uuid']!=item[5:] or receipt['domain_key']!=ids.native_key(item)):
            raise Unavailable('creation_domain_journal_mapping_missing_or_changed')
        version_key='creation-version:'+r.ingress.run+':'+token
        previous=r.store.db.execute('SELECT body FROM meta WHERE key=?',(version_key,)).fetchone()
        version=int(previous[0]) if previous else 0
        if receipt['native_version'] not in (version,version+1):raise Rejected('creation_native_version_gap')
        if type(fact.get('time_ms')) is not int or not 0<=fact['time_ms']<=r.backend.snapshot['run_ms']:
            raise Unavailable('native_creation_run_time_unavailable')
        # Existing ingress validates all quality routes and B owns every draw.
        # B retries the same event ID after an interrupted dispatch; confirmed receipts reconcile
        # in Bridge before its existing intent_is_current check.
        event={'type':kind,'event_token':'native-receipt:'+str(packet['process_started'])+':'+str(packet['epoch'])+':'+str(receipt['sequence']),
            'item_token':token,'actor_epoch':r.backend.snapshot['actor']['epoch'],'time_ms':fact['time_ms'],'payload':dict(payload)}
        if receipt['kind']==2:event['expected_item_revision']=current['revision']
        marker='creation-event:'+r.ingress.run+':'+str(packet['process_started'])+':'+str(packet['epoch'])+':'+str(receipt['sequence'])
        prior=r.store.db.execute('SELECT body FROM meta WHERE key=?',(marker,)).fetchone()
        if prior:
            planned=json.loads(prior[0])
            # Expected revision belongs to the original event, even if ingress
            # already committed before an interrupted B/native dispatch.
            if 'expected_item_revision' in planned:event['expected_item_revision']=planned['expected_item_revision']
            if prior[0]!=canonical(event):raise Rejected('creation_receipt_payload_collision')
        else:
            if receipt['native_version']!=version+1:raise Rejected('creation_native_version_gap')
            if receipt['kind']==2 and (not item or current.get('definition')!=receipt['before_definition']):
                raise Rejected('creation_upgrade_previous_definition_changed')
            with r.store.transaction():
                r.store.db.execute('INSERT INTO meta VALUES(?,?)',(marker,canonical(event)))
                r.store.db.execute('INSERT INTO meta VALUES(?,?)',(marker+':receipt',self._receipt_identity(receipt)))
        original=r.store.db.execute('SELECT body FROM meta WHERE key=?',(marker+':receipt',)).fetchone()
        if original and original[0]!=self._receipt_identity(receipt):raise Rejected('creation_planned_receipt_changed')
        if not original:r.store.db.execute('INSERT INTO meta VALUES(?,?)',(marker+':receipt',self._receipt_identity(receipt)))
        r._event(event)
        if kind=='weapon.acquired' and getattr(r,'invite_transfers',None):
            domain=ids.item_id(r.ingress.run,token)
            weapon=r.rules.state['weapons'].get(domain)
            if weapon and weapon.get('pickup_event'):
                record={k:receipt[k] for k in ('handle','actor','creation_id','definition','attachments','occurred_ms')}
                record.update(domain_uuid=domain[5:],pickup_event=weapon['pickup_event'],actor_epoch=event['actor_epoch'])
                prefix='invite-acquired:'+r.ingress.run+':'+str(receipt['handle'])+':'
                r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',
                                   (prefix+token,canonical(record)))
        r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(version_key,str(receipt['native_version'])))

    def _agree(self,receipt,packet):
        r=self.runtime;ids=r.ingress.ids
        token='creation:native:'+str(packet['process_started'])+':'+str(packet['epoch'])+':'+str(receipt['creation_id'])
        item=ids.item_id(r.ingress.run,token)
        if not item:return
        current=ids.item(item);key=ids.native_key(item)
        if receipt['mapped'] and (receipt['domain_uuid'],receipt['domain_key'],receipt['domain_revision'])==(item[5:],key,current['revision']):return
        status=r.backend.client.creation_agree(epoch=packet['epoch'],process_started=packet['process_started'],creation_id=receipt['creation_id'],
            native_version=receipt['current_version'],domain_item=item,domain_key=key,domain_revision=current['revision'],expected_revision=receipt['domain_revision'])
        if status!=0:r.diagnostics.append({'reason':'native_creation_key_agreement_unavailable','status':status})

    def _renew_agreements(self,packet):
        # Read the bounded table again so an already journaled event can finish
        # its native mapping after a crash between cursor commit and RPC18.
        r=self.runtime;cursor=0
        reader=getattr(r.backend.client,'current_items',None)
        if reader:
            for _ in range(512):
                try:page=reader(cursor)
                except Unavailable:
                    if cursor:raise
                    break
                if (page['epoch'],page['process_started'])!=(packet['epoch'],packet['process_started']):raise Stale('creation_source_epoch_changed')
                for entry in page['items']:
                    receipt=entry['receipt']
                    if receipt['state']==1 and 0<=page['read_ms']-receipt['checked_ms']<2500:self._agree(receipt,page)
                if page['done']:return
                cursor=page['next_index']
            else:raise Unavailable('native_current_items_page_limit')
            cursor=0
        for _ in range(32):
            page=r.backend.client.creation_receipts(cursor)
            if (page['epoch'],page['process_started'])!=(packet['epoch'],packet['process_started']) or not page['source_active']:
                raise Stale('creation_source_epoch_changed')
            for receipt in page['records']:
                cursor=receipt['sequence']
                if receipt['state']==1 and receipt['checked_ms'] and 0<=page['uptime_ms']-receipt['checked_ms']<2500:self._agree(receipt,page)
            if cursor>=packet['last_sequence'] or not page['records']:return
