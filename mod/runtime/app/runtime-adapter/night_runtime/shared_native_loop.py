"""Local native collector and executor backed by authority results, not local B.

Explicit mainline test integration. Ownership and fresh native bindings are still
checked by the existing Bridge/ResidentBackend before every application.
"""
import copy
import json
import uuid

from .backend import Unavailable
from .protocol import Rejected, canonical


class SharedWaiting(Unavailable):pass


class Replica:
    EQUIPMENT_PRESENCE_VERSION=1

    def __init__(self,loop,original):
        self.loop=loop;self.view=copy.deepcopy(original.snapshot(*loop.scope))
        self.state=copy.deepcopy(original.state);self.intents={}

    def snapshot(self,run,player):
        if (run,player)!=self.loop.scope:raise ValueError('shared_replica_scope_changed')
        view=copy.deepcopy(self.view)
        for effect in view.get('active_effects',[]):
            row=self.loop.runtime.store.db.execute('SELECT ack FROM intents WHERE id=?',(effect['intent_id'],)).fetchone()
            ack=json.loads(row[0]) if row and row[0] else None
            effect['acknowledgement']=ack;effect['game_applied']=bool(ack and ack['origin']=='game' and ack['status'] in ('applied','already_applied'))
        view['game_applied']=any(e.get('game_applied') for e in view.get('active_effects',[]))
        return view

    def handle_event(self,event):raise Rejected('shared_replica_never_reduces')
    def acknowledge(self,ack):return ack # Bridge owns local native receipts.
    def intent_is_current(self,intent):return self.intents.get(intent['id'])==intent


class SharedNativeLoop:
    FAMILIES=tuple(range(34))+('prosthesis','shield_parry_growth')

    def __init__(self,runtime,live):
        self.runtime=runtime;self.live=live;self.shared=live.shared_growth
        self.binding=copy.deepcopy(live.growth.binding);self.request=copy.deepcopy(live.handover._request())
        if not self.request or self.request['phase']!='shared-rules':raise Rejected('shared_native_rules_not_active')
        self.scope=(runtime.ingress.run,runtime.ingress.players[runtime.account]);self.account=runtime.account
        self.key='shared-native-loop:'+self.request['id']+':'+self.account
        self.original=runtime.rules
        self.replica=Replica(self,self.original);self.revision=0;self.applied_binding=None;self.central_ids={}
        self._supported(self.replica.state['weapons'])
        saved=self._get('base')
        if saved is None:
            highest=runtime.store.db.execute('SELECT COALESCE(MAX(revision),0) FROM source_heads WHERE run=?',(self.scope[0],)).fetchone()[0]
            saved=dict(offset=highest+1,scope=list(self.scope),binding=self.binding)
            self._put('base',saved)
        if saved['scope']!=list(self.scope) or saved['binding']!=self.binding:raise Rejected('shared_native_saved_scope_changed')
        self.offset=saved['offset'];runtime.rules=self.replica;runtime.bridge.rules=self.replica
        runtime.bridge.shared_executor=self;runtime.shared_loop=self
        from .team_revival import SharedRevivalIngress
        self.revival=getattr(runtime,'revival_ingress',None) or SharedRevivalIngress(runtime)

    def _get(self,key):
        row=self.runtime.store.db.execute('SELECT body FROM meta WHERE key=?',(self.key+':'+key,)).fetchone()
        return json.loads(row[0]) if row else None

    def _put(self,key,value):
        self.runtime.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(self.key+':'+key,canonical(value)))

    def current(self):
        if getattr(self,'retired',False):return False
        try:self.live._current_handover_offers()
        except (Rejected,AttributeError):return False
        request=self.live.handover._request()
        return self.live.growth.binding==self.binding and request and request['id']==self.request['id']

    def retire(self,boundary):
        """A verified expedition end/start retires output, never resumes old B."""
        self._put('retired',boundary);self.retired=True
        r=self.runtime
        r.rules=self.original;r.bridge.rules=self.original;r.bridge.shared_executor=None
        r.shared_loop=None;r.last_binding=None;r.needs_clock_fence=True
        self.live.retire_native_run()

    @staticmethod
    def _supported(weapons):
        for weapon in weapons.values():
            affix=weapon.get('affix')
            if affix and affix['archetype'] not in SharedNativeLoop.FAMILIES:
                raise Unavailable('shared_native_unknown_family')

    def can_apply(self,intent):
        return self.current() and (intent['run'],intent['player'])==self.scope and self.replica.intent_is_current(intent)

    def _import(self,result):
        if result['revision']<=self.revision:return
        r=self.runtime;local_run,local_player=self.scope
        aliases=result['aliases'];mapping={result['run']:local_run,result['player']:local_player,**{v:k for k,v in aliases.items()}}
        # Native source slots remain the same source names; item-specific source
        # names include the domain item ID and need the same inverse mapping.
        ids={intent['id']:'intent:'+str(uuid.uuid5(uuid.UUID(self.request['id']),intent['id'])) for intent in result['intents']}
        self.central_ids={v:k for k,v in ids.items()}
        def mapped(v):
            if isinstance(v,dict):return {mapping.get(k,k):mapped(x) for k,x in v.items()}
            if isinstance(v,list):return [mapped(x) for x in v]
            if isinstance(v,str):
                if v.startswith(self.account+'|'):return v[len(self.account)+1:]
                if v in ids:return ids[v]
                if v in mapping:return mapping[v]
                if v.startswith(('attachment:','item:')):
                    for shared,local in mapping.items():v=v.replace(shared,local)
            return v
        intents=[]
        for source in result['intents']:
            intent=mapped(source)
            delta=result.get('clock_offset',0)
            for obj in (intent,intent['payload']):
                if 'expires_at_ms' in obj:obj['expires_at_ms']=max(0,obj['expires_at_ms']-delta)
            if 'stack_expiries_ms' in intent['payload']:
                intent['payload']['stack_expiries_ms']=[t-delta for t in intent['payload']['stack_expiries_ms']]
            if 'event_time_ms' in intent['expected']:
                stamp=result.get('action_times',{}).get(source['id'])
                if stamp is None:raise Unavailable('shared_action_original_time_missing')
                intent['expected']['event_time_ms']=stamp
            intent['expected']['source_revision']+=self.offset
            r.bridge.contract.validate(intent,'intent');intents.append(intent)
        weapons=mapped(result['weapons_state'])
        self._supported(weapons)
        self.replica.state=dict(players={local_player:mapped(result['player_state'])},weapons=weapons)
        self.replica.view=mapped(result['view']);self.replica.intents={v['id']:v for v in intents}
        for intent in intents:
            r.store.put_message('intents',intent);r.bridge.note_revision(intent)
        self.revision=result['revision']

    def pump(self):
        if not self.current():raise SharedWaiting('shared_native_current_team_unavailable')
        result=self.shared.latest()
        if result:self._import(result)
        pending=self._get('pending')
        if pending:
            try:self.shared.submit(pending['batch'],pending['events'],receipts=pending.get('receipts',[]),transfer=pending.get('transfer'))
            except Rejected as exc:
                if str(exc)!='shared_transfer_waiting_source_drop':raise
                raise SharedWaiting(str(exc)) from None
            if self.account==self.binding['authority']:
                own=self.shared.outgoing_results().get(self.account)
                if own:self.shared.receive_result(own);result=own;self._import(result)
            if not result or result.get('input_id')!=pending['batch']:
                raise SharedWaiting('shared_native_waiting_authority_result')
            decisions=dict(intents=[],views=[self.replica.snapshot(*self.scope)],status=dict(state='planned',game_applied=False),acks=[])
            with self.runtime.store.transaction():
                for event in pending['events']:
                    self.runtime.store.put_message('events',event)
                    self.runtime.store.db.execute("UPDATE events SET state='complete',result=? WHERE id=?",(canonical(decisions),event['id']))
                    if event['type']=='resource.changed' and event['payload'].get('resources'):
                        self._put('resource-basis',event['payload'])
                    if event['type']=='tick':self._put('last-tick',event['time_ms'])
                self.runtime.store.db.execute('DELETE FROM meta WHERE key=?',(self.key+':pending',))

    def handle_event(self,event,*,defer_dispatch=False):
        r=self.runtime;r.bridge.contract.validate(event,'event')
        if (event['run'],event['player'])!=self.scope or event['origin']!=r.backend.origin:
            raise Rejected('shared_native_event_scope_changed')
        if event['origin']=='game' and event['type'] not in r.backend.game_events:
            raise Rejected('shared_native_hook_unavailable')
        self.pump()
        saved=r.store.db.execute('SELECT body,result FROM events WHERE id=?',(event['id'],)).fetchone()
        if saved and saved['result']:
            if saved['body']!=canonical(event):raise Rejected('shared_native_event_collision')
            result=json.loads(saved['result']);result['acks']=self._actions(event);return result
        if event['type']=='tick':
            due=any(i['kind'] in ('resource.delta','ailment.add') or
                    i.get('expires_at_ms',event['time_ms']+1)<=event['time_ms'] for i in self.replica.intents.values())
            if not due or event['time_ms']-(self._get('last-tick') or 0)<250:
                return dict(intents=[],views=[self.replica.snapshot(*self.scope)],status=dict(state='planned'),acks=[])
            # Action consumers have already retried their original record. Late
            # one-shots may now retire as stale, never debit on a later tick.
            for intent in self.replica.intents.values():
                if intent['kind'] in ('resource.delta','ailment.add') and intent['expected']['event_time_ms']<event['time_ms']:
                    r.bridge.dispatch(intent,now_ms=event['time_ms'])
        if event['type'] in ('weapon.acquired','weapon.generated'):
            self._supported({event['item']:event['payload']})
        if event['type']=='resource.changed' and event['payload'].get('resources')=={} and 'equipment_slots' in event['payload']:
            self._put('equipment',event)
            return dict(intents=[],views=[],status=dict(state='planned'),acks=[])
        if event['type']=='resource.changed' and self._get('resource-basis')==event['payload']:
            return dict(intents=[],views=[],status=dict(state='planned'),acks=[])
        events=[event]
        if event['type'] in ('growth.native_trigger','flask.used','parry.resolved','attack.rune_opportunity'):
            proof=self._get('equipment')
            if proof and proof['time_ms']==event['time_ms']:events=[proof,event]
            elif event['type'] in ('growth.native_trigger','parry.resolved'):raise Rejected('shared_native_event_equipment_missing')
        batch=str(uuid.uuid5(uuid.UUID(self.request['id']),event['id']))
        # Validate before persisting so an unsupported hook cannot strand a
        # retry which was never admitted by the authority protocol.
        from .team_shared_growth import EVENTS
        allowed=EVENTS
        if event['type'] not in allowed:raise Unavailable('shared_native_event_not_integrated:'+event['type'])
        receipts=[]
        for local,central in self.central_ids.items():
            if self.replica.intents[local]['kind'] not in ('resource.delta','ailment.add'):continue
            row=r.store.db.execute("SELECT ack FROM intents WHERE id=? AND state='complete'",(local,)).fetchone()
            if row and row[0]:
                ack=json.loads(row[0])
                receipts.append(dict(intent_id=central,status=ack['status'],origin=ack['origin']))
        pending=dict(batch=batch,events=events,receipts=receipts)
        if event['type']=='weapon.dropped' and getattr(self,'native_drop',None):pending['transfer']=self.native_drop
        self._put('pending',pending);self.pump()
        return dict(intents=[],views=[self.replica.snapshot(*self.scope)],status=dict(state='planned'),acks=self._actions(event))

    def _actions(self,event):
        # Replay the decision only while the original native event context is
        # installed by FlaskIngress/RuneProcIngress. Never replay it on a tick.
        if event['type'] not in ('flask.used','attack.rune_opportunity','attack.native_proc'):return []
        return [self.runtime.bridge.dispatch(i,now_ms=event['time_ms']) for i in self.replica.intents.values()
                if i['kind'] in ('resource.delta','ailment.add') and i['expected'].get('event_time_ms')==event['time_ms']]

    def reconcile(self):
        self.pump();acks=[]
        snapshot=self.runtime.backend.snapshot
        binding=canonical(dict(actor=snapshot['actor'],items=snapshot.get('items',[])))
        for intent in self.replica.intents.values():
            if intent['kind'] in ('resource.delta','ailment.add'):continue
            if intent.get('item') and self.runtime.ingress.ids.item(intent['item']).get('owner')!=self.scope[1]:
                # Transfer result precedes the receiver's creation admission.
                # Do not turn this temporary ordering into a terminal stale ACK.
                continue
            if binding==self.applied_binding and self.runtime.bridge.has_confirmed_receipt(intent):continue
            acks.append(self.runtime.bridge.dispatch(intent,now_ms=self.runtime.backend.snapshot['run_ms']))
        if all(a['status'] in ('applied','already_applied') for a in acks):self.applied_binding=binding
        return acks
