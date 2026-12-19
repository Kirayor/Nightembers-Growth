"""Long-running, fixed-authority team service using the existing B/A journals.

Run `python -m night_runtime.team_service --help` for the explicit replay CLI.
Game integration is injected by A and refuses to start without verified identity
and event callbacks. The caller serializes poll/submit on the journal's thread.
"""
import argparse
import copy
import json
import os
from pathlib import Path
import select
import socket
import sys
import threading
import time
import uuid

from . import REVISION
from .backend import ReplayBackend
from .bridge import Bridge
from .coop import CoopRuntime
from .protocol import Rejected,canonical
from .store import Store
from .transport import TeamTransport,exchange,receive_peer_frame,send_frame


class TeamService:
    """Embed on A's event-loop thread; stop() is safe from another thread."""
    def __init__(self,bridge,transport,player_peers,endpoints,peer_secrets,*,
                 verify_member=None,verify_event=None,verify_transfer=None,probe_interval=1.0,timeout=.5,clock=time.monotonic):
        self.bridge,self.transport=bridge,transport
        self.players=dict(player_peers);self.endpoints=dict(endpoints);self.secrets=dict(peer_secrets)
        self.verify_member,self.verify_event=verify_member,verify_event
        self.verify_transfer=verify_transfer
        self.origin=bridge.backend.origin;self.timeout=timeout;self.probe_interval=probe_interval
        if self.origin not in ('game','replay'):raise Rejected('team_backend_origin_invalid')
        if not self.players or any(not isinstance(p,str) or not p or not isinstance(peer,str) or not peer for p,peer in self.players.items()):
            raise Rejected('team_player_peer_binding_required')
        peers=set(self.players.values())
        if transport.peer not in peers or transport.authority not in peers:raise Rejected('team_authority_or_local_peer_not_member')
        needed=peers-{transport.peer} if transport.peer==transport.authority else {transport.authority}
        if set(self.endpoints)!=needed or set(self.secrets)!=needed:raise Rejected('team_peer_endpoints_or_keys_incomplete')
        if any(not isinstance(k,bytes) or len(k)<32 for k in self.secrets.values()) or len(set(self.secrets.values()))!=len(self.secrets):
            raise Rejected('team_peer_keys_invalid_or_reused')
        if any(not isinstance(addr,(tuple,list)) or len(addr)!=2 or not isinstance(addr[0],str) or type(addr[1]) is not int or not 0<addr[1]<65536 for addr in self.endpoints.values()):
            raise Rejected('team_peer_endpoint_invalid')
        if not isinstance(timeout,(int,float)) or not 0<timeout<=10 or not isinstance(probe_interval,(int,float)) or not .05<=probe_interval<=60:
            raise Rejected('team_timing_invalid')
        if self.origin=='game':
            if not callable(verify_member) or not callable(verify_event):raise Rejected('verified_game_identity_and_event_adapter_required')
            if not getattr(bridge.backend,'game_events',None):raise Rejected('verified_game_hooks_unavailable')
        binding=dict(run=transport.run,team=transport.team,authority=transport.authority,term=transport.term,
                     build=transport.build,profile=transport.profile,players=self.players,origin=self.origin)
        self.binding=binding
        for peer in peers:self._verify_member(peer)
        key='team-service-binding:'+transport.run
        row=bridge.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
        encoded=canonical(binding)
        if row and row[0]!=encoded:raise Rejected('team_member_binding_changed_requires_coordinator_rebind')
        if not row:bridge.store.db.execute('INSERT INTO meta VALUES(?,?)',(key,encoded))
        self.runtime=CoopRuntime(bridge,transport,self.players,self._queue_only,self._report)
        self.listener=None;self.stopped=threading.Event();self.owner=threading.get_ident()
        self.connected={peer:False for peer in needed};self.last_problem={};self.next_probe=0.0
        self.revival_source=None;self.revival_status=None
        self.clock=clock;self.clock_started=clock()
        self.clock_base=self._clock({})

    def _thread(self):
        if threading.get_ident()!=self.owner:raise RuntimeError('team_service_requires_serial_owner_thread')

    def _verify_member(self,peer):
        if self.origin=='game' and self.verify_member(peer,dict(self.binding)) is not True:
            raise Rejected('verified_game_member_binding_unavailable')

    @staticmethod
    def _queue_only(target,envelope):
        # Avoid nested request deadlock when a reporting peer is waiting for its
        # event result; the normal outbox loop dispatches after that response.
        raise OSError('queued_for_team_service')

    def start(self,address):
        self._thread()
        if self.listener is not None:raise RuntimeError('team_service_already_started')
        if self.stopped.is_set():raise RuntimeError('team_service_stopped')
        listener=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
        if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
            listener.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        else:listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        try:listener.bind(tuple(address));listener.listen(16);listener.setblocking(False)
        except Exception:listener.close();raise
        self.listener=listener
        return listener.getsockname()

    def stop(self):
        self.stopped.set()
        # The owner poll closes the socket; no SQLite access from this thread.

    def close(self):
        self._thread();self.stopped.set()
        if self.listener is not None:self.listener.close();self.listener=None

    def _validate_event(self,peer,event):
        if not isinstance(event,dict):raise Rejected('team_event_invalid')
        self.bridge.contract.validate(event,'event')
        if event['origin']!=self.origin or event['run']!=self.transport.run:
            raise Rejected('team_event_origin_or_run_mismatch')
        if event.get('team')!=self.transport.team or event.get('authority')!=self.transport.authority:
            raise Rejected('team_event_authority_identity_mismatch')
        if self.players.get(event['player'])!=peer:raise Rejected('team_event_player_not_owned_by_peer')
        if event['type']=='weapon.transferred':
            payload=event['payload'];source=payload.get('from_player');target=payload.get('to_player')
            if (source!=event['player'] or not isinstance(target,str) or target not in self.players or source==target or
                not isinstance(event.get('item'),str) or not event['item']):
                raise Rejected('team_transfer_participant_or_item_binding_invalid')
            # Authentication identifies the reporting peer, not a native UID
            # handoff. A must supply a durable, independently verified proof.
            if self.origin=='game' and (not callable(self.verify_transfer) or
                self.verify_transfer(peer,copy.deepcopy(event),copy.deepcopy(self.binding)) is not True):
                raise Rejected('verified_cross_player_transfer_unavailable')
        if event['type'] in ('session.start','session.end') and peer!=self.transport.authority:
            raise Rejected('only_authority_controls_session')
        if event['type']=='session.start':
            players=event['payload']['players']
            members=[x.get('id') if isinstance(x,dict) else x for x in players]
            if (event['payload']['profile']!=self.transport.profile or len(members)!=len(set(members))
                    or set(members)!=set(self.players)):raise Rejected('team_session_profile_or_roster_mismatch')
        self._verify_member(peer)
        if self.origin=='game' and self.verify_event(peer,event) is not True:
            raise Rejected('verified_game_event_evidence_unavailable')

    def attach_native_revival_source(self,ingress,account,client,*,process_started,run_binding,evidence):
        """Attach the existing native connection to this service's owner loop."""
        self._thread()
        from .team_revival import NativeRevivalSource
        source=NativeRevivalSource(self,ingress,account,client,process_started=process_started,
                                   run_binding=run_binding,evidence=evidence)
        self.revival_source=source;self.revival_status=source.status
        return dict(self.revival_status)

    def submit_native_revival(self,ingress,account,record,*,process_started,run_binding,evidence):
        """Submit one local recipient's receipt through the existing authority.

        Game use retains both ingress hook admission and verify_event/member
        checks. A remote actor observation is never translated to a local report.
        """
        self._thread()
        if (ingress.origin!=self.origin or ingress.run!=self.transport.run or
                ingress.team!=self.transport.team or self.players.get(ingress.players.get(account))!=self.transport.peer):
            raise Rejected('revival_local_team_binding_mismatch')
        event=ingress.native_revival(account,record,process_started=process_started,
                                    run_binding=run_binding,evidence=evidence)
        return self.submit_event(dict(event,authority=self.transport.authority))

    def submit_event(self,event):
        """Submit only the local peer's normalized event; followers never run B."""
        self._thread()
        if self.stopped.is_set():raise Rejected('team_service_stopped')
        self._validate_event(self.transport.peer,event)
        if self.transport.peer==self.transport.authority:
            return self.runtime.process_event(event)
        report=dict(id=event['id'],time_ms=event['time_ms'],event=event)
        self.transport.enqueue('observation',report,target=self.transport.authority,time_ms=event['time_ms'])
        self.flush(self.transport.authority)
        row=self.bridge.store.db.execute('SELECT response FROM outbox WHERE run=? AND source=? AND json_extract(body,\'$.message.id\')=?',
                 (self.transport.run,self.transport.peer+'=>'+self.transport.authority,event['id'])).fetchone()
        return json.loads(row[0]) if row and row[0] else dict(status='paused',reason='authority_unavailable_event_saved',origin=self.origin)

    def submit_growth_batch(self,batch_id,events):
        """Forward one event-time weapon observation, without reducing locally.

        The equipment proof and state199 trigger must be in the same batch.
        Source clocks stay in the saved report; only the authority assigns the
        common processing time. This route deliberately excludes timed actions,
        revival and transfer: their event-time/lineage proofs are separate.
        """
        self._thread()
        if self.stopped.is_set():raise Rejected('team_service_stopped')
        if not isinstance(batch_id,str) or not 0<len(batch_id)<=256:raise Rejected('team_growth_batch_id_required')
        report=dict(id=self.transport.run+':growth-batch:'+canonical([self.transport.peer,batch_id]),
                    batch_id=batch_id,events=copy.deepcopy(events))
        self._validate_growth_batch(self.transport.peer,report)
        if self.transport.peer==self.transport.authority:
            return self._process_growth_batch(self.transport.peer,report)
        # No sender uptime in the transport clock: peers have unrelated origins.
        envelope=self.transport.enqueue('observation',report,target=self.transport.authority)
        self.flush(self.transport.authority)
        row=self.bridge.store.db.execute('SELECT response FROM outbox WHERE run=? AND source=? AND sequence=?',
            (self.transport.run,self.transport.peer+'=>'+self.transport.authority,envelope['sequence'])).fetchone()
        return json.loads(row[0]) if row and row[0] else dict(status='paused',reason='authority_unavailable_event_saved',origin=self.origin)

    def _validate_growth_batch(self,peer,report):
        if (not isinstance(report,dict) or set(report)!={'id','batch_id','events'} or
            not isinstance(report['batch_id'],str) or not 0<len(report['batch_id'])<=256 or
            report['id']!=self.transport.run+':growth-batch:'+canonical([peer,report['batch_id']])):
            raise Rejected('team_growth_batch_identity_invalid')
        events=report['events']
        if not isinstance(events,list) or not 1<=len(events)<=32:raise Rejected('team_growth_batch_size_invalid')
        allowed={'weapon.acquired','weapon.upgraded','weapon.equipped','weapon.dropped','resource.changed','growth.native_trigger'}
        seen=set();proof=None
        for event in events:
            self._validate_event(peer,event)
            if event['type'] not in allowed:raise Rejected('team_growth_batch_event_not_supported')
            if event['id'] in seen:raise Rejected('team_growth_batch_duplicate_event')
            seen.add(event['id'])
            if (event['time_ms'],event['player'])!=(events[0]['time_ms'],events[0]['player']):
                raise Rejected('team_growth_batch_requires_one_observation')
            payload=event['payload']
            if event['type']=='resource.changed':
                if (set(payload)!={'resources','equipment_slots','held_slots','actor_epoch','binding_epoch'} or
                    payload['resources']!={}):raise Rejected('team_growth_batch_equipment_only')
                proof=payload
            elif event['type']=='growth.native_trigger':
                if proof is None or any(payload.get(key)!=proof.get(key) for key in ('held_slots','actor_epoch','binding_epoch')):
                    raise Rejected('team_growth_batch_equipment_proof_required')
                proof=None
            else:proof=None

    def _process_growth_batch(self,peer,report):
        if self.transport.peer!=self.transport.authority:raise Rejected('only_authority_accepts_reports')
        db=self.bridge.store.db;key='team-growth-batch:'+report['id']
        with self.bridge.store.transaction():
            saved=db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
            if saved:
                batch=json.loads(saved[0])
                if batch['report']!=report:raise Rejected('team_growth_batch_payload_collision')
            else:
                # One timestamp for the whole observation, persisted before B.
                # A retry or helper restart must never retime a native receipt.
                stamp=max(self._clock({})+1,self.clock_base+int(max(0,self.clock()-self.clock_started)*1000))
                normalized=[]
                for sequence,event in enumerate(report['events']):
                    event_key='team-growth-event:'+canonical([self.transport.run,peer,event['id']])
                    if db.execute('SELECT 1 FROM meta WHERE key=?',(event_key,)).fetchone():
                        raise Rejected('team_growth_event_rebatched')
                    db.execute('INSERT INTO meta VALUES(?,?)',(event_key,canonical(report['id'])))
                    ident='event:'+str(uuid.uuid5(uuid.NAMESPACE_URL,canonical([self.transport.run,peer,event['id']])))
                    normalized.append(dict(copy.deepcopy(event),id=ident,time_ms=stamp,sequence=sequence))
                batch=dict(report=report,events=normalized)
                db.execute('INSERT INTO meta VALUES(?,?)',(key,canonical(batch)))
                db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',('run-clock:'+self.transport.run,str(stamp)))
        results=[]
        for event in batch['events']:
            result=self.runtime.process_event(event)
            results.append(dict(id=event['id'],status=result['status']))
            state=result['status'].get('state') if isinstance(result['status'],dict) else result['status']
            if state not in ('planned','acknowledged'):
                return dict(status=state,results=results,origin=self.origin)
        return dict(status='processed',results=results,origin=self.origin)

    def _report(self,peer,message,now_ms):
        if self.transport.peer!=self.transport.authority:raise Rejected('only_authority_accepts_reports')
        if 'events' in message:return self._process_growth_batch(peer,message)
        event=message['event'] # Already validated before inbox admission.
        try:return self.runtime.process_event(event)
        except (Rejected,ValueError) as exc:return dict(status='rejected',reason=str(exc),origin=self.origin)

    def _probe(self,target):
        return dict(probe=dict(v=1,revision=REVISION,run=self.transport.run,team=self.transport.team,
            source=self.transport.peer,target=target,authority=self.transport.authority,term=self.transport.term,
            build=self.transport.build,profile=self.transport.profile,origin=self.origin))

    def _validate_probe(self,peer,probe):
        expected=self._probe(self.transport.peer)['probe']|{'source':peer,'target':self.transport.peer}
        if probe!=expected:raise Rejected('team_probe_binding_mismatch')
        self._verify_member(peer)
        return dict(status='ready',origin=self.origin,run=self.transport.run,team=self.transport.team,
                    authority=self.transport.authority,build=self.transport.build,profile=self.transport.profile,term=self.transport.term)

    def _contact(self,peer,message):
        self._verify_member(peer)
        try:
            if self.listener is None:
                response=exchange(tuple(self.endpoints[peer]),message,self.secrets[peer],timeout=self.timeout)
            else:
                # Peers may report and deliver at the same time. Wait for network
                # IO off-thread while the journal's owner keeps serving inbound
                # requests; handlers queue outputs and never recursively flush.
                done=threading.Event();answer=[];failure=[]
                def request():
                    try:answer.append(exchange(tuple(self.endpoints[peer]),message,self.secrets[peer],timeout=self.timeout))
                    except Exception as exc:failure.append(exc)
                    finally:done.set()
                worker=threading.Thread(target=request,daemon=True);worker.start()
                try:
                    while not done.is_set():self._receive_one(min(self.timeout,.02))
                finally:worker.join()
                if failure:raise failure[0]
                response=answer[0]
            if not isinstance(response,dict):raise Rejected('team_response_invalid')
            if 'service_error' in response:raise Rejected(response['service_error'])
            self.connected[peer]=True;self.last_problem.pop(peer,None)
            return response
        except (OSError,TimeoutError,ValueError,Rejected) as exc:
            self.connected[peer]=False;self.last_problem[peer]=str(exc)
            raise

    def _clock(self,envelope):
        row=self.bridge.store.db.execute('SELECT body FROM meta WHERE key=?',('run-clock:'+self.transport.run,)).fetchone()
        return max(envelope.get('sent_time_ms',0),int(row[0]) if row else 0)

    def _authorization(self,intent,clock):
        confirmed=self.bridge.has_confirmed_receipt(intent)
        if self.bridge.current_rejection(intent,execution=not confirmed):return False
        if intent.get('expires_at_ms') is not None and clock>=intent['expires_at_ms']:return False
        if intent['kind'] in ('resource.delta','ailment.add') and intent.get('expected',{}).get('event_time_ms',clock)<clock:return False
        return True

    def _record_ack(self,envelope,ack):
        intent=envelope['message'];spec=self.bridge.contract.spec['ack']
        if (not isinstance(ack,dict) or ack.get('intent_id')!=intent['id'] or
            ack.get('status') not in spec['statusValues'] or ack.get('origin')!=self.origin):
            raise Rejected('team_peer_ack_contract_mismatch')
        if ack['status'] in ('applied','already_applied') and ack.get('observed') is None:
            raise Rejected('team_peer_receipt_observation_missing')
        if ack['status']=='failed':return False # Receiver must reconcile an uncertain attempt, never blindly repeat it.
        old=self.bridge.store.db.execute('SELECT ack FROM intents WHERE id=?',(intent['id'],)).fetchone()
        previous=json.loads(old[0]) if old and old[0] else None
        confirmed=previous and previous.get('status') in ('applied','already_applied')
        if not confirmed:
            self.bridge.store.db.execute("UPDATE intents SET state='complete',ack=? WHERE id=?",(canonical(ack),intent['id']))
            callback=getattr(self.bridge.rules,'acknowledge',None)
            if callback:callback(ack)
        return True

    def flush(self,target=None):
        """Retry persisted frames; each target keeps its own sequence order."""
        self._thread();results=[]
        blocked=set()
        for envelope in self.transport.pending():
            peer=envelope.get('target')
            if target is not None and peer!=target or peer in blocked:continue
            if peer not in self.endpoints:raise Rejected('outbox_target_not_in_team_binding')
            clock=self._clock(envelope)
            allowed=self._authorization(envelope['message'],clock) if envelope['kind']=='intent' else True
            try:
                result=self._contact(peer,dict(envelope=envelope,execute=allowed,now_ms=clock))
                if envelope['kind']=='intent':
                    if not self._record_ack(envelope,result):blocked.add(peer);results.append(result);continue
                self.transport.delivered(envelope['sequence'],result,target=peer)
                results.append(result)
            except (OSError,TimeoutError,ValueError,Rejected):
                blocked.add(peer)
        return results

    def retry_unsupported(self,peer=None):
        """A calls this when new evidence may make a current unsupported output viable."""
        self._thread();count=0
        for row in self.bridge.store.db.execute('SELECT source,sequence,body,response FROM outbox WHERE run=? AND response IS NOT NULL',(self.transport.run,)).fetchall():
            envelope=json.loads(row['body']);response=json.loads(row['response'])
            if envelope['kind']!='intent' or response.get('status')!='unsupported' or peer is not None and envelope['target']!=peer:continue
            if not self._authorization(envelope['message'],self._clock(envelope)):continue
            self.bridge.store.db.execute('UPDATE outbox SET response=NULL WHERE run=? AND source=? AND sequence=?',
                                         (self.transport.run,row['source'],row['sequence']));count+=1
        if self.transport.peer==self.transport.authority and peer in (None,self.transport.peer):
            # A locally delivered attachment may have waited for the same
            # verified recipient binding as a remote delivery. It was never
            # placed in the transport outbox; retry only on A's explicit call.
            for row in self.bridge.store.db.execute("""SELECT body FROM intents WHERE state='prepared'
                    OR (state='complete' AND json_extract(ack,'$.status')='unsupported')""").fetchall():
                intent=json.loads(row['body'])
                if (intent.get('run')!=self.transport.run or intent.get('kind')!='attachment.replace' or
                    self.players.get(intent.get('player'))!=self.transport.peer):continue
                clock=self._clock({'sent_time_ms':0})
                if not self._authorization(intent,clock):continue
                ack=self.runtime.dispatch(intent,now_ms=clock)
                if ack['status']!='unsupported':
                    callback=getattr(self.bridge.rules,'acknowledge',None)
                    if callback:callback(ack)
                    count+=1
        return count

    def _handle(self,peer,wire):
        self._verify_member(peer)
        if not isinstance(wire,dict):raise Rejected('team_wire_invalid')
        if set(wire)=={'probe'}:return self._validate_probe(peer,wire['probe'])
        if set(wire)!={'envelope','execute','now_ms'} or type(wire['execute']) is not bool or type(wire['now_ms']) is not int:
            raise Rejected('team_wire_invalid')
        envelope=wire['envelope']
        if not isinstance(envelope,dict) or envelope.get('source')!=peer:raise Rejected('team_authenticated_peer_mismatch')
        if envelope.get('kind')=='observation':
            if not wire['execute'] or self.transport.peer!=self.transport.authority:raise Rejected('team_report_wrong_target')
            message=envelope.get('message',{})
            if not isinstance(message,dict):raise Rejected('team_report_invalid')
            if 'events' in message:self._validate_growth_batch(peer,message)
            else:
                event=message.get('event');self._validate_event(peer,event)
                if message.get('id')!=event['id'] or message.get('time_ms')!=event['time_ms']:
                    raise Rejected('team_report_identity_mismatch')
        if envelope.get('kind')=='intent' and peer!=self.transport.authority:raise Rejected('only_authority_sends_intents')
        return self.runtime.receive(envelope,execute=wire['execute'],now_ms=wire['now_ms'])

    def _receive_one(self,timeout):
        ready,_,_=select.select([self.listener],[],[],max(0,min(timeout,1)))
        result=None
        if ready:
            connection,_=self.listener.accept()
            with connection:
                connection.settimeout(self.timeout)
                try:
                    peer,wire=receive_peer_frame(connection,self.secrets)
                    try:
                        result=self._handle(peer,wire)
                        self.connected[peer]=True;self.last_problem.pop(peer,None)
                    except (Rejected,ValueError) as exc:result=dict(service_error=str(exc))
                    send_frame(connection,result,self.secrets[peer])
                except (OSError,TimeoutError,ValueError,Rejected):pass
        return result

    def poll(self,timeout=.05,*,flush=True):
        self._thread()
        if self.stopped.is_set():self.close();return None
        if self.listener is None:raise RuntimeError('team_service_not_started')
        if self.revival_source is not None:
            from .backend import Unavailable,Stale
            try:self.revival_status=self.revival_source.poll()
            except (Rejected,Unavailable,Stale,OSError) as exc:
                self.revival_status=dict(status='paused',reason=str(exc),origin=self.origin)
        if self.transport.peer!=self.transport.authority and time.monotonic()>=self.next_probe:
            self.next_probe=time.monotonic()+self.probe_interval
            try:
                response=self._contact(self.transport.authority,self._probe(self.transport.authority))
                expected=dict(status='ready',origin=self.origin,run=self.transport.run,team=self.transport.team,
                    authority=self.transport.authority,build=self.transport.build,profile=self.transport.profile,term=self.transport.term)
                if response!=expected:raise Rejected('team_probe_response_mismatch')
            except (OSError,TimeoutError,ValueError,Rejected) as exc:
                self.connected[self.transport.authority]=False;self.last_problem[self.transport.authority]=str(exc)
        result=self._receive_one(timeout)
        if flush:self.flush()
        return result

    def status(self):
        self._thread()
        authority=self.transport.authority
        available=self.transport.peer==authority or self.connected.get(authority,False)
        return dict(origin=self.origin,run=self.transport.run,peer=self.transport.peer,authority=authority,
                    authority_available=available,status='ready' if available else 'paused',
                    reason=None if available else self.last_problem.get(authority,'authority_not_connected'),
                    connected=dict(self.connected),pending=len(self.transport.pending()),revival_source=self.revival_status,game_verified=False if self.origin=='replay' else None)


def main(argv=None):
    parser=argparse.ArgumentParser(description='Fixed-authority team service; standalone CLI is replay-only')
    parser.add_argument('--config',type=Path,required=True,help='replay binding/endpoints; peer keys are environment-variable names')
    parser.add_argument('--journal',type=Path,required=True);parser.add_argument('--rules-db',type=Path)
    parser.add_argument('--events',type=Path,help='optional local replay JSONL events')
    args=parser.parse_args(argv);cfg=json.loads(args.config.read_text(encoding='utf-8-sig'))
    if cfg.get('origin')!='replay':raise SystemExit('Standalone CLI supports replay only; game requires A verified adapters')
    endpoints={p:tuple(v['address']) for p,v in cfg['peers'].items()};secrets={}
    for peer,value in cfg['peers'].items():
        raw=os.environ.get(value['key_env'])
        if raw is None:raise SystemExit('Missing peer session-key environment variable')
        try:secrets[peer]=bytes.fromhex(raw)
        except ValueError:raise SystemExit('Peer session key must be hexadecimal') from None
    store=Store(args.journal);backend=ReplayBackend();rules=None;bridge=None;service=None
    try:
        for player,peer in cfg['players'].items():
            if peer==cfg['peer']:backend.actor(cfg['run'],player,epoch=cfg.get('actor_epoch',1))
        if cfg['peer']==cfg['authority']:
            if args.rules_db is None:raise SystemExit('Authority needs --rules-db')
            if args.rules_db.resolve()==args.journal.resolve():raise SystemExit('Rule and bridge journals must be separate')
            core_path=Path(__file__).resolve().parents[2]/'gameplay-core'
            sys.path.insert(0,str(core_path))
            from gameplay_core import GameplayCore
            rules=GameplayCore(args.rules_db)
        bridge=Bridge(store,rules,backend)
        for entry in cfg.get('replay_items',[]):
            if cfg['players'].get(entry['owner'])!=cfg['peer']:raise SystemExit('Replay item must belong to this peer')
            item=bridge.identities.stable('item',cfg['run'],entry['token'],evidence='replay',domain_id=entry['item'])
            saved=bridge.identities.item(item)
            if not saved:bridge.identities.update_item(item,owner=entry['owner'],definition=entry['definition'],quality=entry['quality'])
            elif any(saved.get(k)!=entry[k] for k in ('owner','definition','quality')):
                raise SystemExit('Replay item evidence conflicts with saved identity')
        transport=TeamTransport(store,run=cfg['run'],team=cfg['team'],local_peer=cfg['peer'],
              authority_peer=cfg['authority'],build=cfg['build'],profile=cfg['profile'])
        service=TeamService(bridge,transport,cfg['players'],endpoints,secrets)
        address=service.start(tuple(cfg['listen']))
        print(canonical(dict(event='started',address=address,**service.status())),flush=True)
        if args.events:
            for line in args.events.read_text(encoding='utf-8-sig').splitlines():
                if line.strip():service.submit_event(json.loads(line))
        while not service.stopped.is_set():service.poll(.1)
    except KeyboardInterrupt:pass
    finally:
        if service:service.close()
        if bridge:bridge.close()
        if rules:rules.close()
        store.close()


if __name__=='__main__':main()
