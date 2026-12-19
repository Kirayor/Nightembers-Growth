"""Durable original state199 trigger receipts; B owns all growth rules."""
import json
from .backend import Unavailable,Stale
from .protocol import canonical
from .kill_markers import project

class NativeGrowthIngress:
    def __init__(self,runtime):self.r=runtime;self.reason=None

    def _source(self,packet=None,previous=False):
        r=self.r;packet=packet or getattr(r.observed_source,'growth',None)
        if not packet or not packet.get('enabled'):return None
        binding=r.backend.snapshot['actor'] if r.backend.snapshot else None
        if previous:
            player=r.ingress.players.get(r.account);saved=r.rules.state['players'].get(player,{})
            binding=dict(key=packet['actor_key'],epoch=saved.get('actor_epoch'),binding_epoch=saved.get('binding_epoch'))
        if not binding:return None
        scope=(r.info['process_started'],binding['key'],binding['epoch'])
        if tuple(packet[k]for k in ('process_started','actor_key','actor_epoch'))!=scope or packet['lost'] or not previous and not packet['ready']:
            self.reason='native_growth_scope_unavailable';return None
        if not previous and self.reason=='native_growth_scope_unavailable':
            self.reason=None
        prefix='native-growth:'+r.ingress.run+':'+str(scope[0])+':'+str(packet['producer_key'])+':'+str(scope[2])+':'
        return packet,scope,prefix,binding['binding_epoch']

    def _number(self,prefix,key):
        row=self.r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+key,)).fetchone()
        return int(row[0])if row else 0

    def peek(self):
        source=self._source()
        if not source:return None
        packet,scope,prefix,binding=source;credited=self._number(prefix,'credited')
        row=self.r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+'event:'+str(credited+1),)).fetchone()
        if row:return json.loads(row[0])['returned_ms']
        page=self.r.backend.client.growth_packet(credited)
        return page['records'][0]['returned_ms']if page['records']else None

    def consume_previous(self,packet):
        if packet['last_sequence']==packet['acknowledged']:return 0
        source=self._source(packet,previous=True)
        if not source:raise Unavailable('previous_native_growth_binding_unavailable')
        return self._consume(source,previous=True)

    def consume(self,limit=None):
        source=self._source()
        return self._consume(source,limit)if source else 0

    def _consume(self,source,limit=None,previous=False):
        r=self.r;packet,scope,prefix,binding=source;producer=packet['producer_key']
        cursor=self._number(prefix,'archived');credited=self._number(prefix,'credited');processed=0
        for _ in range(16):
            packet=r.backend.client.growth_packet(cursor)
            if tuple(packet[k]for k in ('process_started','actor_key','actor_epoch'))!=scope or packet['producer_key']!=producer or packet['lost']:
                raise Stale('native_growth_scope_changed')
            if credited<packet['acknowledged']:raise Unavailable('native_growth_durable_commit_missing')
            for event in packet['records']:
                if event['sequence']!=cursor+1:raise Unavailable('native_growth_history_gap')
                with r.store.transaction():
                    key=prefix+'event:'+str(event['sequence']);body=canonical(event);old=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
                    if old and old[0]!=body:raise Stale('native_growth_archive_collision')
                    r.store.db.execute('INSERT OR IGNORE INTO meta VALUES(?,?)',(key,body));cursor=event['sequence']
                    r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(prefix+'archived',str(cursor)))
            if cursor>=packet['last_sequence']:break
            if not packet['records']:raise Unavailable('native_growth_page_missing')
        else:raise Unavailable('native_growth_backlog_limit')
        for sequence in range(credited+1,cursor+1):
            row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+'event:'+str(sequence),)).fetchone()
            if not row:raise Unavailable('native_growth_durable_history_gap')
            event=json.loads(row[0])
            if event['returned_ms']<r.native_run.scope['clock_origin_ms']:
                self.reason='native_growth_prior_run_receipt_archived'
            else:
                if not event['equipment_valid'] or event['steam_id']!=int(r.account.split(':')[-1]):raise Stale('native_growth_event_owner_changed')
                token='growth-trigger:native:'+str(scope[0])+':'+str(producer)+':'+str(event['call_id'])
                key=prefix+'facts:'+str(sequence);saved=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
                if saved:facts=json.loads(saved[0])
                else:
                    carried=getattr(r.rules,'per_item_growth',False)
                    stamp=r.native_run.clock(event['returned_ms'])
                    layout=project(r,event['items'],event['equipment'],event['creation_epoch'],allow_partial=carried,carried_growth=carried,growth_time=stamp)
                    facts=dict(time_ms=stamp,actor_epoch=scope[2],binding_epoch=binding,**layout)
                    r.store.db.execute('INSERT INTO meta VALUES(?,?)',(key,canonical(facts)))
                stamp=facts['time_ms'];actor_epoch=facts['actor_epoch'];binding_epoch=facts['binding_epoch']
                emit=self._previous_event if previous else r._event
                partial='equipment_presence' in facts
                equipment={'equipment_presence':facts['equipment_presence'],'growth_receipt':token} if partial else {
                    'equipment_slots':facts['equipment_slots'],'held_slots':facts['held_slots']}
                emit({'type':'resource.changed','time_ms':stamp,'event_token':token+':equipment','actor_epoch':actor_epoch,
                    'payload':{'resources':{},'binding_epoch':binding_epoch,**equipment}})
                feedback=None if previous else getattr(r,'growth_feedback',None);before=None
                if feedback:
                    try:before=feedback.before()
                    except Exception as exc:feedback.latest={'status':'unavailable','reason':str(exc)}
                result=emit({'type':'growth.native_trigger','time_ms':stamp,'event_token':token,'actor_epoch':actor_epoch,
                    'payload':{'trigger_id':token,'source_kind':'native_state199_successor','source_id':'native-state199:'+str(scope[0])+':'+str(producer),
                        'actor_epoch':actor_epoch,'binding_epoch':binding_epoch,'held_slots':facts['held_slots']}})
                if feedback:
                    try:feedback.after(event,before,result)
                    except Exception as exc:feedback.latest={'status':'unavailable','reason':str(exc)}
                self.reason=None
            credited=sequence;processed+=1
            r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(prefix+'credited',str(credited)))
            if limit is not None and processed>=limit:break
        if credited>packet['acknowledged']:
            status=r.backend.client.growth_acknowledge(process_started=scope[0],producer_key=producer,actor_epoch=scope[2],expected_ack=packet['acknowledged'],consumed=credited)
            if status!=1:raise Unavailable('native_growth_commit_ack_pending')
        return processed

    def _previous_event(self,fact):
        r=self.r;hooks=r.ingress.verified_hooks;events=r.backend.game_events
        # Only the already verified retained receipt may reduce old B state.
        # Its intents wait for a new current binding; old memory is not used.
        kind=fact['type'];r.ingress.verified_hooks=hooks|{kind};r.backend.game_events=events|{kind}
        try:
            event=r.ingress.event(kind,r.account,fact['payload'],time_ms=fact['time_ms'],event_token=fact['event_token'],
                actor_epoch=fact['actor_epoch'],evidence='verified_hook')
            return r.bridge.handle_event(event,defer_dispatch=True)
        finally:r.ingress.verified_hooks=hooks;r.backend.game_events=events
