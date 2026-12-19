"""Owner-thread export of committed local growth into the agreed team journal.

The stream preserves the local checkpoint, fixed random decisions and subsequent
events. Receiving it is not permission to execute a second reducer or game write.
Local execution remains authoritative until the output handover is implemented.
"""
import copy
import json
import threading
import uuid

from . import REVISION
from .protocol import Rejected, canonical
from .transport import TeamTransport, MAX_FRAME


class TeamGrowthStream:
    def __init__(self, store, account, *, profile='vanilla'):
        self.store=store;self.account=account;self.profile=profile
        self.owner=threading.get_ident();self.binding=None;self.transport=None
        self.shared=None
        self.latest=dict(status='waiting',archive_only=True,gameplay_authorized=False)

    def _thread(self):
        if threading.get_ident()!=self.owner:raise RuntimeError('growth_stream_requires_owner_thread')

    def pause(self, reason='current_team_binding_unavailable'):
        self._thread();self.binding=None;self.transport=None
        self.latest=dict(status='paused',reason=reason,archive_only=True,gameplay_authorized=False)

    def bind(self, proposal):
        self._thread()
        if proposal is None:self.pause();return
        if self.binding==proposal:return
        members={p['account'] for p in proposal['basis']['players']}
        if self.account not in members or proposal['authority'] not in members or proposal['basis']['profile']!=self.profile:
            raise Rejected('growth_stream_member_binding_mismatch')
        self.transport=TeamTransport(self.store,run=proposal['run'],team=proposal['team'],local_peer=self.account,
            authority_peer=proposal['authority'],build=REVISION,profile=self.profile,term=proposal['term'])
        self.binding=copy.deepcopy(proposal)

    def _source(self, peer):
        if self.binding is None:raise Rejected('growth_stream_binding_unavailable')
        source=next((p for p in self.binding['basis']['players'] if p['account']==peer),None)
        if source is None:raise Rejected('growth_stream_peer_not_in_binding')
        return source

    def _key(self, name, peer=None):
        return 'team-growth-stream:'+canonical([self.binding['run'],peer or self.account,name])

    def _get(self, key):
        row=self.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else None

    def _put(self,key,value):
        self.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,canonical(value)))

    def capture(self, runtime):
        """Called after SoloRuntime.step; no extra game connection or native ACK."""
        self._thread();source=self._source(self.account);run=source['local_run']
        from .team_growth_handover import fence
        held=fence(self.store,run)
        stopped=held is not None and held['source']==source and held['shared_run']==self.binding['run']
        if (runtime.store is not self.store or runtime.ingress.run!=run or runtime.account!=self.account or
            (not stopped and (not runtime.backend.snapshot or runtime.backend.scope!=(run,runtime.ingress.players.get(self.account))))):
            raise Rejected('growth_stream_local_runtime_scope_unavailable')
        player=runtime.ingress.players[self.account];origin=runtime.backend.origin
        cursor_key=self._key('capture');plan=self._get(cursor_key+':pending')
        if plan:self._enqueue(plan['report'],plan['cursor'],cursor_key)
        cursor=self._get(cursor_key)
        if cursor is None:
            # Both databases and the native source are owned by this thread.
            # Refuse an unfinished B decision instead of seeding past it.
            rows=self.store.db.execute("SELECT rowid,body,result FROM events WHERE json_extract(body,'$.run')=? ORDER BY rowid",(run,)).fetchall()
            if any(row['result'] is None for row in rows):raise Rejected('growth_stream_local_decision_pending')
            state=runtime.rules.db.execute('SELECT state FROM core_runs WHERE run=?',(run,)).fetchone()
            if not state:raise Rejected('growth_stream_local_rules_missing')
            state=json.loads(state[0])
            if set(state['players'])!={player} or state['origin']!=origin or state['ended']:
                raise Rejected('growth_stream_checkpoint_requires_active_local_run')
            decisions=runtime.rules.db.execute('SELECT rowid,key,request,result FROM core_decisions WHERE run=? ORDER BY rowid',(run,)).fetchall()
            cursor=dict(event=rows[-1]['rowid'] if rows else 0,decision=decisions[-1]['rowid'] if decisions else 0,
                        player=player,origin=origin)
            report=dict(kind='checkpoint',source=source,player=player,origin=origin,
                        event_through=cursor['event'],decision_through=cursor['decision'],state=state,
                        rules_settings=runtime.rules.db.execute('SELECT data FROM core_settings WHERE id=1').fetchone()[0],
                        decisions=[dict(row) for row in decisions])
            self._enqueue(report,cursor,cursor_key)
        else:
            if (cursor['player'],cursor['origin'])!=(player,origin):raise Rejected('growth_stream_local_identity_changed')
            rows=self.store.db.execute("SELECT rowid,body,result FROM events WHERE rowid>? AND json_extract(body,'$.run')=? ORDER BY rowid LIMIT 32",(cursor['event'],run)).fetchall()
            complete=[]
            for row in rows:
                if row['result'] is None:break
                complete.append(dict(rowid=row['rowid'],event=json.loads(row['body'])))
            if complete:
                decisions=runtime.rules.db.execute('SELECT rowid,key,request,result FROM core_decisions WHERE run=? AND rowid>? ORDER BY rowid',(run,cursor['decision'])).fetchall()
                updated=dict(cursor,event=complete[-1]['rowid'],decision=decisions[-1]['rowid'] if decisions else cursor['decision'])
                report=dict(kind='events',source=source,player=player,origin=origin,
                    event_after=cursor['event'],event_through=updated['event'],decision_after=cursor['decision'],decision_through=updated['decision'],
                    events=complete,decisions=[dict(row) for row in decisions])
                self._enqueue(report,updated,cursor_key)
        pending=self.pending()
        self.latest=dict(status='queued' if pending else 'archived',pending=len(pending),
                         archive_only=True,gameplay_authorized=False)
        return copy.deepcopy(self.latest)

    def _enqueue(self, report, cursor, cursor_key):
        report=dict(report,id=self._key('report:'+str(cursor['event'])),run=self.binding['run'],team=self.binding['team'],v=1)
        # Leave room for identity observations and the authenticated envelope.
        if len(canonical(report).encode('utf-8'))>MAX_FRAME//2:raise Rejected('growth_stream_report_exceeds_frame_limit')
        self._put(cursor_key+':pending',dict(report=report,cursor=cursor))
        envelope=self.transport.enqueue('observation',report,target=self.binding['authority'])
        # enqueue is durable first. A crash here resubmits the same report ID.
        with self.store.transaction():
            self._put(cursor_key,cursor)
            self.store.db.execute('DELETE FROM meta WHERE key=?',(cursor_key+':pending',))
        if self.account==self.binding['authority']:
            self.acknowledge(self.accept(self.account,envelope))

    def pending(self):
        self._thread()
        if self.transport is None:return []
        return [e for e in self.transport.pending() if e['kind']=='observation' and e['message'].get('kind') in ('checkpoint','events','shared-growth')]

    def bootstrap_rules(self, core):
        """Explicit preparation only: never called by the live gameplay loop.

        Reports after each checkpoint must still be caught up before execution
        can switch. Source cursors in the result identify that exact boundary.
        """
        self._thread()
        if self.binding is None or self.account!=self.binding['authority']:
            raise Rejected('growth_stream_authority_unavailable')
        reports=[]
        for source in self.binding['basis']['players']:
            rows=self.store.db.execute('''SELECT i.body FROM inbox i JOIN transport_result r
                ON i.run=r.run AND i.source=r.source AND i.sequence=r.sequence
                WHERE i.run=? AND i.source=? ORDER BY i.sequence''',
                (self.binding['run'],source['account'])).fetchall()
            checkpoints=[json.loads(row[0])['message'] for row in rows if json.loads(row[0])['message'].get('kind')=='checkpoint']
            if len(checkpoints)!=1:raise Rejected('growth_stream_complete_checkpoint_set_required')
            reports.extend(checkpoints)
        return core.bootstrap_team_growth(self.binding,reports)

    def outgoing(self):
        values=self.pending()
        return copy.deepcopy(values[0]) if values else None

    def catch_up_rules(self,core):
        """Explicit archived-event preparation; does not switch live execution."""
        self._thread()
        if self.binding is None or self.account!=self.binding['authority']:
            raise Rejected('growth_stream_authority_unavailable')
        rows=self.store.db.execute('''SELECT i.body FROM inbox i JOIN transport_result r
            ON i.run=r.run AND i.source=r.source AND i.sequence=r.sequence
            WHERE i.run=? ORDER BY i.rowid''',(self.binding['run'],)).fetchall()
        applied=0
        for row in rows:
            report=json.loads(row[0])['message']
            if report.get('kind')=='events':
                result=core.catch_up_team_growth(self.binding,report)
                applied+=not result['duplicate']
        return dict(status='caught_up_to_archived_reports',reports_applied=applied,gameplay_authorized=False)

    def acknowledge(self, ack):
        self._thread()
        if not isinstance(ack,dict) or ack.get('status') not in ('archived','shared_processed'):return
        if self.binding is None or (ack.get('run'),ack.get('source'),ack.get('authority'))!=(self.binding['run'],self.account,self.binding['authority']):
            raise Rejected('growth_stream_ack_scope_mismatch')
        for envelope in self.pending():
            if envelope['sequence']==ack.get('sequence'):
                if envelope['message']['id']!=ack.get('id'):raise Rejected('growth_stream_ack_id_mismatch')
                self.transport.delivered(envelope['sequence'],ack,target=self.binding['authority']);return

    def accept(self, peer, envelope):
        self._thread()
        if self.binding is None or self.account!=self.binding['authority']:raise Rejected('growth_stream_authority_unavailable')
        if not isinstance(envelope,dict) or envelope.get('source')!=peer or envelope.get('kind')!='observation':
            raise Rejected('growth_stream_authenticated_source_mismatch')
        if envelope.get('message',{}).get('kind')=='shared-growth':
            if self.shared is None:raise Rejected('shared_rules_processor_unavailable')
            return self.shared.accept(peer,envelope)
        source=self._source(peer);report=envelope.get('message')
        if (not isinstance(report,dict) or report.get('v')!=1 or report.get('source')!=source or
            report.get('origin') not in ('game','replay') or not isinstance(report.get('player'),str) or
            any(type(report.get(k)) is not int or report[k]<0 for k in ('event_through','decision_through')) or
            report.get('id')!=self._key('report:'+str(report.get('event_through')),peer)):
            raise Rejected('growth_stream_report_scope_mismatch')
        # Check the report before transport persists its sequence. A malformed
        # report must not occupy the next slot and block a corrected retry.
        if report.get('kind')=='checkpoint':
            state=report.get('state')
            if (not isinstance(state,dict) or not isinstance(state.get('players'),dict) or
                set(state['players'])!={report['player']} or state.get('origin')!=report['origin'] or
                not state.get('started') or state.get('ended') or state.get('profile')!=self.profile):
                raise Rejected('growth_stream_checkpoint_invalid')
            decision_after=0
        elif report.get('kind')=='events':
            if any(type(report.get(k)) is not int or report[k]<0 for k in ('event_after','decision_after')):
                raise Rejected('growth_stream_cursor_invalid')
            events=report.get('events');after=report['event_after'];decision_after=report['decision_after']
            if not isinstance(events,list) or not 1<=len(events)<=32:raise Rejected('growth_stream_events_invalid')
            for entry in events:
                if not isinstance(entry,dict) or not isinstance(entry.get('event'),dict):
                    raise Rejected('growth_stream_event_invalid')
                event=entry['event'];ordinal=entry.get('rowid')
                if (type(ordinal) is not int or ordinal<=after or
                    (event.get('run'),event.get('player'),event.get('origin'))!=(source['local_run'],report['player'],report['origin'])):
                    raise Rejected('growth_stream_event_identity_mismatch')
                after=ordinal
            if after!=report['event_through']:raise Rejected('growth_stream_event_cursor_mismatch')
        else:raise Rejected('growth_stream_kind_invalid')
        decisions=report.get('decisions');keys=set()
        if not isinstance(decisions,list):raise Rejected('growth_stream_decisions_invalid')
        for decision in decisions:
            if (not isinstance(decision,dict) or type(decision.get('rowid')) is not int or decision['rowid']<=decision_after or
                not isinstance(decision.get('key'),str) or not decision['key'] or decision['key'] in keys or
                not all(isinstance(decision.get(k),str) for k in ('request','result'))):
                raise Rejected('growth_stream_decision_invalid')
            json.loads(decision['request']);json.loads(decision['result'])
            decision_after=decision['rowid'];keys.add(decision['key'])
        if decision_after!=report['decision_through']:raise Rejected('growth_stream_decision_cursor_mismatch')
        def archive(kind,message):
            key=self._key('received',peer);saved=self._get(key)
            ack=dict(status='archived',id=message['id'],run=self.binding['run'],source=peer,
                     authority=self.account,sequence=envelope['sequence'],gameplay_authorized=False)
            if saved and (saved.get('last_report'),saved.get('sequence'))==(message['id'],envelope['sequence']):return ack
            if message.get('kind')=='checkpoint':
                if saved is not None:raise Rejected('growth_stream_checkpoint_already_exists')
            elif message.get('kind')=='events':
                if (saved is None or (message.get('event_after'),message.get('decision_after'),message['player'],message['origin'])!=
                    (saved['event_through'],saved['decision_through'],saved['player'],saved['origin'])):
                    raise Rejected('growth_stream_checkpoint_or_cursor_missing')
            shared_player='player:'+str(uuid.uuid5(uuid.UUID(self.binding['run'][4:]),peer))
            # Original bodies and decisions remain in the transport inbox. Keep
            # an explicit alias, never infer native item identity from a handle.
            with self.store.transaction():
                self._put(key,dict(player=message['player'],shared_player=shared_player,origin=message['origin'],
                    local_run=source['local_run'],event_through=message['event_through'],decision_through=message['decision_through'],
                    last_report=message['id'],sequence=envelope['sequence']))
            return ack
        return self.transport.accept(envelope,archive)
