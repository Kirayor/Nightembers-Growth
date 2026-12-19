"""Post-handover authority reduction over the existing authenticated connection.

Recipients execute their own view through the opt-in SharedNativeLoop.
"""
import copy
import json
import uuid

from .protocol import Contract, Rejected, canonical
from .transport import MAX_FRAME

EVENTS=frozenset(('weapon.acquired','weapon.generated','weapon.upgraded','weapon.equipped','weapon.dropped',
    'resource.changed','growth.native_trigger','tick','combo.changed','parry.resolved','player.died',
    'grace.snapshot','grace.counter','player.rescued','flask.used','attack.rune_opportunity','attack.native_proc',
    'ailment.triggered','backlash.observed'))
ACTION_EVENTS=('flask.used','attack.rune_opportunity','attack.native_proc')
IDENTITIES=('parry_id','opportunity_id','native_trigger','rescue_id')

class TeamSharedGrowth:
    def __init__(self, stream, handover):
        self.stream=stream;self.handover=handover;self.core=None;self.active_run=None

    def _request(self):
        request=self.handover._request()
        if not request or request['phase']!='shared-rules':raise Rejected('shared_rules_not_active')
        if request['binding']!=self.stream.binding:raise Rejected('shared_rules_binding_changed')
        return request

    def _key(self,name):return self.stream._key('shared-rules:'+name)

    def activate(self,core,offers):
        s=self.stream;s._thread()
        if not s.binding or s.account!=s.binding['authority']:raise Rejected('shared_rules_authority_required')
        run=s.binding['run']
        request=self.handover._request()
        if not request or request['phase'] not in ('ready','shared-rules'):raise Rejected('shared_rules_ready_handover_required')
        if request['phase']=='ready':self.handover.prepare(core,offers)
        row=core.db.execute('SELECT body FROM core_team_bootstrap WHERE run=?',(s.binding['run'],)).fetchone()
        if not row or json.loads(row[0])['binding']!=s.binding:raise Rejected('shared_rules_database_binding_mismatch')
        seed=json.loads(row[0]);saved=s._get(self._key('state'))
        if saved:
            if saved['handover']!=request['id']:raise Rejected('shared_rules_handover_changed')
            if saved.get('last_event') and not core.db.execute('SELECT 1 FROM core_events WHERE run=? AND event=?',(s.binding['run'],saved['last_event'])).fetchone():
                raise Rejected('shared_rules_database_behind_delivery')
        else:
            sources={}
            for account,alias in seed['aliases'].items():
                progress=core.db.execute('SELECT body FROM core_team_progress WHERE run=? AND account=?',(s.binding['run'],account)).fetchone()
                progress=json.loads(progress[0]) if progress else seed['source_cursors'][account]
                sources[account]=dict(alias,items=progress.get('items',alias['items']),
                    time_ms=progress.get('source_time') or progress['local_time_ms'])
                sources[account]['clock_offset']=seed['source_cursors'][account].get('clock_offset',0)
                sources[account]['action_times']={}
            floor=core.db.execute('SELECT COALESCE(MAX(ordinal),0) FROM core_intents WHERE run=?',(run,)).fetchone()[0]
            s._put(self._key('state'),dict(handover=request['id'],revision=0,active=None,sources=sources,last_event=None,action_floor=floor))
        self.core=core;self.active_run=run;request['phase']='shared-rules';s._put(s._key('handover-request'),request)
        return dict(status='authority_rules_active',gameplay_authorized=False)

    def submit(self,batch_id,events,*,receipts=(),transfer=None):
        s=self.stream;s._thread();request=self._request()
        if not isinstance(batch_id,str) or not 0<len(batch_id)<=128:raise Rejected('shared_rules_batch_id_invalid')
        source=s._source(s.account)
        report=dict(v=1,kind='shared-growth',run=s.binding['run'],team=s.binding['team'],source=source,
            handover=request['id'],batch_id=batch_id,id='team-shared-input:'+canonical([s.binding['run'],s.account,batch_id]),events=copy.deepcopy(events),receipts=list(receipts))
        if transfer is not None:report['transfer']=copy.deepcopy(transfer)
        self.validate(s.account,report)
        envelope=s.transport.enqueue('observation',report,target=s.binding['authority'])
        if s.account==s.binding['authority']:s.acknowledge(s.accept(s.account,envelope))
        return dict(status='submitted',id=report['id'],gameplay_authorized=False)

    def validate(self,peer,report):
        s=self.stream;request=self._request();source=s._source(peer)
        expected='team-shared-input:'+canonical([s.binding['run'],peer,report.get('batch_id')])
        if (report.get('v')!=1 or report.get('kind')!='shared-growth' or report.get('source')!=source or
            report.get('run')!=s.binding['run'] or report.get('team')!=s.binding['team'] or
            report.get('handover')!=request['id'] or report.get('id')!=expected or
            not isinstance(report.get('batch_id'),str) or not 0<len(report['batch_id'])<=128):
            raise Rejected('shared_rules_report_scope_invalid')
        from .shared_transfers import validate
        validate(peer,report.get('transfer'),source)
        events=report.get('events');contract=Contract();seen=set();proof=None
        receipts=report.get('receipts',[])
        if not isinstance(receipts,list) or any(not isinstance(a,dict) or
            not isinstance(a.get('intent_id'),str) or a.get('origin') not in ('game','replay') or
            a.get('status') not in ('applied','already_applied','unsupported','stale','failed') for a in receipts):
            raise Rejected('shared_rules_receipt_invalid')
        if not isinstance(events,list) or not 1<=len(events)<=32:raise Rejected('shared_rules_batch_size_invalid')
        if len(canonical(report).encode('utf-8'))>MAX_FRAME//2:raise Rejected('shared_rules_batch_too_large')
        for event in events:
            contract.validate(event,'event')
            if event['run']!=source['local_run'] or event['id'] in seen or event['time_ms']!=events[0]['time_ms']:
                raise Rejected('shared_rules_event_scope_or_observation_invalid')
            seen.add(event['id']);kind=event['type'];p=event['payload']
            if kind not in EVENTS:
                raise Rejected('shared_rules_event_not_supported')
            if kind=='resource.changed':
                proof=p if 'equipment_slots' in p and 'held_slots' in p else None
            elif kind=='growth.native_trigger' or kind=='parry.resolved' and (event['origin']=='game' or 'held_slots' in p or 'binding_epoch' in p):
                if proof is None or any(proof.get(k)!=p.get(k) for k in ('actor_epoch','binding_epoch','held_slots')):
                    raise Rejected('shared_rules_equipment_proof_required')
                proof=None
            else:proof=None

    def accept(self,peer,envelope):
        s=self.stream;s._thread()
        if s.account!=s.binding['authority'] or self.core is None:raise Rejected('shared_rules_authority_core_unavailable')
        if envelope.get('source')!=peer or envelope.get('kind')!='observation':raise Rejected('shared_rules_authenticated_source_mismatch')
        self.validate(peer,envelope['message'])
        return s.transport.accept(envelope,lambda kind,message:self._process(peer,message,envelope['sequence']))

    def _process(self,peer,report,transport_sequence):
        s=self.stream;run=s.binding['run'];state=s._get(self._key('state'));key=self._key('batch:'+report['id'])
        batch=s._get(key)
        if batch and batch['report']!=report:raise Rejected('shared_rules_batch_collision')
        if batch and batch.get('ack'):return batch['ack']
        if state['active'] not in (None,report['id']):raise Rejected('shared_rules_previous_batch_requires_recovery')
        if batch is None:
            source=copy.deepcopy(state['sources'][peer]);events=report['events'];stamp=events[0]['time_ms']
            origin=self.core._load(run)['origin']
            if stamp<source['time_ms']:raise Rejected('shared_rules_source_time_reversed')
            from .shared_transfers import prepare
            drops,transfer=prepare(state,peer,report,source,self.core._load(run))
            normalized=[];shared_time=max(self.core._load(run)['now_ms']+1,stamp+source.get('clock_offset',0))
            if transfer:
                transfer.update(time_ms=shared_time,sequence=0,team=s.binding['team'],authority=s.binding['authority'])
                Contract().validate(transfer,'event');normalized.append(transfer)
            for i,raw in enumerate(events):
                if raw['player']!=source['source_player'] or raw['origin']!=origin:raise Rejected('shared_rules_event_owner_mismatch')
                item=raw.get('item')
                if item and item not in source['items']:
                    if raw['type'] not in ('weapon.acquired','weapon.generated'):raise Rejected('shared_rules_item_alias_missing')
                    source['items'][item]='item:'+str(uuid.uuid5(uuid.UUID(run[4:]),canonical([peer,item])))
                if raw['type']=='resource.changed':
                    refs=raw['payload'].get('equipment_slots',[])+list(raw['payload'].get('held_slots',{}).values())+list(raw['payload'].get('equipment_presence',{}))
                    if any(ref is not None and ref not in source['items'] for ref in refs):raise Rejected('shared_rules_equipment_alias_missing')
                mapping={source['source_player']:source['player'],**source['items']}
                def mapped(v):
                    if isinstance(v,dict):return {mapping.get(k,k):mapped(x) for k,x in v.items()}
                    if isinstance(v,list):return [mapped(x) for x in v]
                    return mapping.get(v,v) if isinstance(v,str) else v
                event=mapped(raw);event.update(run=run,team=s.binding['team'],authority=s.binding['authority'],
                    id='event:'+str(uuid.uuid5(uuid.NAMESPACE_URL,canonical([run,peer,raw['id']]))),time_ms=shared_time,sequence=i+int(transfer is not None))
                for name in IDENTITIES:
                    if name in event['payload']:event['payload'][name]=peer+'|'+event['payload'][name]
                if raw['type']=='player.rescued' and event['payload'].get('rescued_player')!=source['player']:
                    raise Rejected('shared_rescue_requires_recipient_local_receipt')
                if raw['type']=='backlash.observed':
                    for value in event['payload'].get('groups',{}).values():
                        if isinstance(value,dict):value['expires_at_ms']+=shared_time-stamp
                if self.core.db.execute('SELECT 1 FROM core_events WHERE run=? AND event=?',(run,event['id'])).fetchone():
                    raise Rejected('shared_rules_event_already_consumed')
                normalized.append(event)
            source['time_ms']=stamp
            batch=dict(report=report,events=normalized,source=source,drops=drops)
            state['active']=report['id']
            with s.store.transaction():s._put(key,batch);s._put(self._key('state'),state)
        # B commits each decision before the next event. A crash after a draw
        # resumes the exact canonical event; it cannot reroll that decision.
        for event in batch['events']:
            result=self.core.handle_event(event)
            if result['status']['buffered']:raise Rejected('shared_rules_dependency_unresolved')
            if event['type'] in ACTION_EVENTS:
                for intent in result['intents']:
                    if (intent['player']==batch['source']['player'] and intent['kind'] in ('resource.delta','ailment.add')
                        and intent['expected'].get('event_time_ms')==event['time_ms']):
                        batch['source'].setdefault('action_times',{})[intent['id']]=report['events'][0]['time_ms']
        revision=state['revision']+1;outputs={}
        sources=dict(state['sources']);sources[peer]=batch['source']
        sources[peer]['input_id']=report['batch_id']
        basis=self.core._load(run)
        for ack in report.get('receipts',[]):
            row=self.core.db.execute("SELECT player,origin,body FROM core_intents WHERE run=? AND json_extract(body,'$.id')=?",(run,ack.get('intent_id'))).fetchone()
            if not row or row['player']!=batch['source']['player'] or row['origin']!=ack.get('origin'):
                raise Rejected('shared_receipt_owner_mismatch')
            self.core.acknowledge(ack)
        for account,source in sources.items():
            outputs[account]=dict(run=run,team=s.binding['team'],handover=state['handover'],account=account,
                player=source['player'],revision=revision,view=self.core.snapshot(run,source['player']),gameplay_authorized=False,
                input_id=source.get('input_id'),aliases=source['items'],
                clock_offset=source.get('clock_offset',0),action_times=source.get('action_times',{}),
                player_state=basis['players'][source['player']],
                weapons_state={item:basis['weapons'][item] for item in source['items'].values() if item in basis['weapons']},
                intents=[json.loads(row[0]) for row in self.core.db.execute("SELECT body FROM core_intents WHERE run=? AND player=? AND current=1 AND (source NOT LIKE 'event:%' OR (ordinal>? AND ack IS NULL)) ORDER BY ordinal",(run,source['player'],state.get('action_floor',0)))])
            pending_ids={intent['id'] for intent in outputs[account]['intents']}
            outputs[account]['action_times']={key:stamp for key,stamp in source.get('action_times',{}).items() if key in pending_ids}
            source['action_times']=outputs[account]['action_times']
            if len(canonical(outputs[account]).encode('utf-8'))>MAX_FRAME//2:raise Rejected('shared_rules_result_too_large')
        ack=dict(status='shared_processed',run=run,source=peer,authority=s.account,sequence=transport_sequence,
                 id=report['id'],revision=revision,gameplay_authorized=False)
        state.update(active=None,revision=revision,last_event=batch['events'][-1]['id'],sources=sources,drops=batch.get('drops',{}));batch['ack']=ack
        with s.store.transaction():
            s._put(key,batch);s._put(self._key('state'),state)
            for account,output in outputs.items():s._put(self._key('result:'+account),output)
        return ack

    def outgoing_results(self):
        if not self.stream.binding or self.stream.account!=self.stream.binding['authority'] or self.core is None:return {}
        return {p['account']:self.stream._get(self._key('result:'+p['account'])) for p in self.stream.binding['basis']['players']}

    def receive_result(self,result):
        s=self.stream;s._thread();request=self._request()
        if result is None:return
        player='player:'+str(uuid.uuid5(uuid.UUID(s.binding['run'][4:]),s.account))
        if (result.get('run')!=s.binding['run'] or result.get('team')!=s.binding['team'] or result.get('handover')!=request['id'] or
            result.get('account')!=s.account or result.get('player')!=player or result.get('gameplay_authorized') is not False or
            type(result.get('revision')) is not int or result['revision']<1 or
            result.get('view',{}).get('player')!=player or result['view'].get('run')!=s.binding['run']):
            raise Rejected('shared_rules_result_scope_invalid')
        old=s._get(self._key('local-result'))
        if old and old['revision']>result['revision']:return
        if old and old['revision']==result['revision'] and old!=result:raise Rejected('shared_rules_result_revision_collision')
        s._put(self._key('local-result'),result)

    def latest(self):
        if self.stream.binding is None:return None
        return self.stream._get(self._key('local-result'))
