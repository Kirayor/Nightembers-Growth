"""Owned native attack opportunities; B alone decides probability and cost."""
import json
from .backend import Unavailable,Stale
from .protocol import canonical
from .kill_markers import project


class RuneProcIngress:
    def __init__(self,runtime):self.r=runtime;self.reason=None

    def _source(self):
        r=self.r;packet=getattr(r.observed_source,'rune_proc',None)
        if not packet or not packet.get('enabled'):return None
        binding=r.backend.snapshot['actor'];scope=(r.info['process_started'],binding['key'],binding['epoch'])
        if tuple(packet[k]for k in ('process_started','actor_key','actor_epoch'))!=scope or not packet['ready'] or packet['lost']:
            self.reason='native_rune_proc_scope_unavailable';return None
        return packet,scope,'native-rune-proc:'+r.ingress.run+':'+str(scope[0])+':'+str(scope[2])+':'

    def _number(self,prefix,key):
        row=self.r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+key,)).fetchone()
        return int(row[0])if row else 0

    def peek(self):
        source=self._source()
        if not source:return None
        packet,scope,prefix=source;credited=self._number(prefix,'credited')
        row=self.r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+'event:'+str(credited+1),)).fetchone()
        if row:return json.loads(row[0])['returned_ms']
        page=self.r.backend.client.rune_proc_packet(credited)
        return page['records'][0]['returned_ms']if page['records']else None

    def consume(self,limit=None):
        source=self._source()
        if not source:return 0
        r=self.r;packet,scope,prefix=source;cursor=self._number(prefix,'archived');credited=self._number(prefix,'credited');processed=0
        for _ in range(16):
            packet=r.backend.client.rune_proc_packet(cursor)
            if tuple(packet[k]for k in ('process_started','actor_key','actor_epoch'))!=scope or not packet['ready'] or packet['lost']:
                raise Stale('native_rune_proc_scope_changed')
            if credited<packet['acknowledged']:raise Unavailable('native_rune_proc_archive_missing')
            for event in packet['records']:
                if event['sequence']!=cursor+1:raise Unavailable('native_rune_proc_history_gap')
                with r.store.transaction():
                    key=prefix+'event:'+str(event['sequence']);old=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone();body=canonical(event)
                    if old and old[0]!=body:raise Stale('native_rune_proc_archive_collision')
                    r.store.db.execute('INSERT OR IGNORE INTO meta VALUES(?,?)',(key,body))
                    cursor=event['sequence'];r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(prefix+'archived',str(cursor)))
            if cursor>=packet['last_sequence']:break
            if not packet['records']:raise Unavailable('native_rune_proc_page_missing')
        else:raise Unavailable('native_rune_proc_backlog_limit')
        for sequence in range(credited+1,cursor+1):
            row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+'event:'+str(sequence),)).fetchone()
            if not row:raise Unavailable('native_rune_proc_durable_history_gap')
            event=json.loads(row[0]);stamp=r.native_run.clock(event['returned_ms'])
            clock=r.store.db.execute('SELECT body FROM meta WHERE key=?',('run-clock:'+r.ingress.run,)).fetchone()
            if clock is not None and stamp<int(clock[0])or not 0<=packet['read_ms']-event['returned_ms']<2500:
                self.reason='native_rune_proc_historical_event_skipped'
            elif not event['equipment_valid']or event['steam_id']!=int(r.account.split(':')[-1])or not event['balance_status']:
                self.reason='native_rune_proc_event_facts_unavailable'
            else:
                layout=project(r,event['items'],event['equipment'],event['creation_epoch'],allow_partial=False)
                binding_epoch=r.backend.snapshot['actor']['binding_epoch']
                token='rune-opportunity:native:'+str(scope[0])+':'+str(scope[2])+':'+str(event['call_id'])
                r._event({'type':'resource.changed','time_ms':stamp,'event_token':token+':equipment','actor_epoch':scope[2],
                    'payload':{'resources':{'runes':event['balance']},'binding_epoch':binding_epoch,
                        'equipment_slots':layout['equipment_slots'],'held_slots':layout['held_slots']}})
                r.backend.active_rune_proc_event=dict(event,run_ms=stamp,opportunity_id=token)
                try:
                    r._event({'type':'attack.rune_opportunity','time_ms':stamp,'event_token':token,'actor_epoch':scope[2],
                        'payload':{'opportunity_id':token,'balance':event['balance'],'actor_epoch':scope[2],'binding_epoch':binding_epoch}})
                    self.reason=None
                finally:r.backend.active_rune_proc_event=None
            credited=sequence;processed+=1
            r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(prefix+'credited',str(credited)))
            if limit is not None and processed>=limit:break
        if credited>packet['acknowledged']:
            status=r.backend.client.rune_proc_acknowledge(process_started=scope[0],actor_epoch=scope[2],expected_ack=packet['acknowledged'],consumed=credited)
            if status!=1:raise Unavailable('native_rune_proc_ack_pending')
        return processed


def consume_action_sources(runtime):
    """Flask, attack and revival facts share the event-local monotonic fence."""
    sources=(runtime.flask_ingress,runtime.rune_proc_ingress,runtime.native_growth_ingress)
    shared=getattr(runtime,'shared_loop',None)
    revival=shared.revival if shared else getattr(runtime,'revival_ingress',None)
    if revival is not None:sources=(*sources,revival)
    parry=getattr(runtime,'parry_ingress',None)
    if parry is not None:sources=(*sources,parry)
    for _ in range(128):
        pending=[(stamp,index,source)for index,source in enumerate(sources)if (stamp:=source.peek())is not None]
        if not pending:return
        _,_,source=min(pending,key=lambda row:row[:2])
        if source.consume(limit=1)!=1:raise Unavailable('native_action_source_did_not_advance')
    if any(source.peek()is not None for source in sources):raise Unavailable('native_action_source_backlog_limit')
