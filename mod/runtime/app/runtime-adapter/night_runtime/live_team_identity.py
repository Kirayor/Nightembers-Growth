"""Live peer identity observations on the existing authenticated TCP transport.

The game pipe stays on the solo runtime's owner thread. Network threads only
exchange identity snapshots, scoped Ququ observations and committed growth
reports. Ququ leases require the existing confirmed team binding; growth
authorization remains unchanged. Engine writes stay on the native game thread.
"""
import copy
import json
import queue
from pathlib import Path
import secrets
import socket
import threading
import time

from . import REVISION
from .protocol import Rejected, canonical
from .team_identity import observe
from .transport import exchange, receive_peer_frame, send_frame

MAX_AGE = 2.0


def _address(value):
    if (not isinstance(value, list) or len(value) != 2 or not isinstance(value[0], str)
            or not value[0] or type(value[1]) is not int or not 0 < value[1] < 65536):
        raise ValueError('identity_endpoint_must_be_host_and_port')
    return tuple(value)


def load_config(path):
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    local = data['account'];peers = data['peers']
    def account(value):
        return isinstance(value, str) and value.startswith('account:steam:') and value[14:].isdecimal() and int(value[14:]) > 0
    if not account(local) or not isinstance(peers, dict) or not 1 <= len(peers) <= 2 or local in peers:
        raise ValueError('identity_config_requires_two_or_three_distinct_accounts')
    endpoints = {};keys = {}
    for peer, entry in peers.items():
        if not account(peer):raise ValueError('identity_peer_account_invalid')
        endpoints[peer] = _address(entry['address']);keys[peer] = bytes.fromhex(entry['key'])
        if len(keys[peer]) != 32:raise ValueError('identity_peer_key_requires_32_bytes')
    if len(set(keys.values())) != len(keys):raise ValueError('identity_peer_keys_must_be_distinct')
    authority=data.get('authority')
    if authority is not None and authority not in {local,*peers}:raise ValueError('identity_authority_must_be_configured_member')
    mainline=data.get('shared_native_mainline',False)
    if type(mainline) is not bool or mainline and authority is None:raise ValueError('shared_native_mainline_requires_explicit_authority')
    return dict(account=local, listen=_address(data['listen']), endpoints=endpoints, keys=keys,authority=authority,shared_native_mainline=mainline)


def _validate(value, account):
    if not isinstance(value, dict) or value.get('status') != 'observed' or value.get('account') != account:
        raise Rejected('identity_current_account_unavailable')
    if value.get('observation_only') is not True or value.get('gameplay_authorized') is not False:
        raise Rejected('identity_observation_boundary_invalid')
    if not isinstance(value.get('local_run'), str) or not value['local_run']:
        raise Rejected('identity_local_run_missing')
    for key in ('process_started','lifecycle_epoch','boundary_sequence','local_key','native_session'):
        if type(value.get(key)) is not int or value[key] <= 0:raise Rejected('identity_scope_invalid')
    members = value.get('members')
    if not isinstance(members, list) or len(members) > 64:raise Rejected('identity_members_invalid')
    keys = [m.get('key') if isinstance(m,dict) else None for m in members]
    if any(type(k) is not int or k <= 0 for k in keys) or len(set(keys)) != len(keys):
        raise Rejected('identity_member_keys_invalid')
    return set(keys) | {value['local_key']}


def _scope(value):
    return canonical({k:v for k,v in value.items() if k not in ('read_ms','last_sequence','reward_support')})


class LiveIdentity:
    def __init__(self, config, *, profile='vanilla', clock=time.monotonic, store=None):
        self.account=config['account'];self.endpoints=config['endpoints'];self.keys=config['keys']
        self.clock=clock;self.profile=profile;self.lock=threading.Lock()
        self.local=None;self.sampled=0;self.generation=0;self.results={};self.pending=set();self.next_poll=0
        self.binding=None;self.coordination=None;self.reward_binding=None
        self.growth=None;self.growth_outgoing=None;self.growth_incoming=queue.Queue(maxsize=8)
        self.handover=None;self.handover_offer=None
        self.shared_growth=None;self.shared_results={}
        self.growth_receipts={}
        self.native_mainline=config.get('shared_native_mainline',False);self.native_core=None;self.native_status=None
        if config.get('authority'):
            if store is None:raise ValueError('team_binding_journal_required')
            from .team_binding import TeamBinding
            self.binding=TeamBinding(store,self.account,config['authority'],{self.account,*self.keys},profile=profile,clock=clock)
            self.coordination=copy.deepcopy(self.binding.offer)
            last=store.db.execute('SELECT body FROM meta WHERE key=?',('team-binding-last:'+config['authority'],)).fetchone()
            if last:self.reward_binding=json.loads(last[0])
            from .team_growth_stream import TeamGrowthStream
            self.growth=TeamGrowthStream(store,self.account,profile=profile)
            from .team_growth_handover import TeamGrowthHandover
            self.handover=TeamGrowthHandover(self.growth)
            from .team_shared_growth import TeamSharedGrowth
            self.shared_growth=TeamSharedGrowth(self.growth,self.handover);self.growth.shared=self.shared_growth
        self.stopped=threading.Event();self.workers=[]
        self.listener=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
        if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):self.listener.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        try:self.listener.bind(config['listen']);self.listener.listen(8);self.listener.settimeout(.1)
        except BaseException:self.listener.close();raise
        self.server=threading.Thread(target=self._serve,daemon=True);self.server.start()

    def _header(self, peer):
        value=dict(v=1,kind='live-team-identity',revision=REVISION,profile=self.profile,
                    source=self.account,target=peer)
        if self.native_mainline:value['shared_native_mainline']=1
        return value

    def _current(self):
        with self.lock:
            if self.stopped.is_set() or self.local is None or not 0 <= self.clock()-self.sampled < MAX_AGE:
                raise Rejected('identity_local_observation_expired')
            return copy.deepcopy(self.local)

    def _reward_subset_pair(self,local,remote):
        from .reward_team import confirmed_subset
        with self.lock:binding=copy.deepcopy(self.reward_binding)
        return confirmed_subset(binding,[local,remote])

    def _pair(self, peer, local, remote):
        a=_validate(local,self.account);b=_validate(remote,peer)
        if local['native_session'] != remote['native_session']:raise Rejected('identity_native_session_mismatch')
        if local['local_key']==remote['local_key'] or a != b or (len(a) != len(self.keys)+1 and not self._reward_subset_pair(local,remote)):
            raise Rejected('identity_mutual_membership_mismatch')
        if remote['local_key'] not in a or local['local_key'] not in b:
            raise Rejected('identity_peer_not_in_current_team')

    def _reply(self, peer, request):
        expected=self._header(self.account)|dict(source=peer)
        if not isinstance(request,dict) or any(request.get(k)!=v for k,v in expected.items()):
            raise Rejected('identity_request_binding_mismatch')
        nonce=request.get('challenge')
        if not isinstance(nonce,str) or len(nonce)!=32:raise Rejected('identity_challenge_invalid')
        local=self._current();self._pair(peer,local,request.get('observation'))
        with self.lock:
            coordination=copy.deepcopy(self.coordination);handover=copy.deepcopy(self.handover_offer)
            shared=copy.deepcopy(self.shared_results.get(peer))
        reply=self._header(peer)|dict(challenge=nonce,observation=local,coordination=coordination,growth_handover=handover,shared_growth=shared)
        if request.get('growth_report') is not None:
            if self.growth is None:reply['growth_ack']=dict(status='paused',reason='growth_stream_not_configured')
            else:
                # Native work can outlast the socket's owner-wait window. The
                # next identical retry must receive the already committed ACK,
                # rather than starving every message behind it in the outbox.
                body=canonical(request['growth_report'])
                with self.lock:committed=self.growth_receipts.get(peer)
                if committed and committed[0]==body:
                    reply['growth_ack']=copy.deepcopy(committed[1]);return reply
                done=threading.Event();answer=[]
                try:self.growth_incoming.put_nowait((peer,request['growth_report'],done,answer))
                except queue.Full:reply['growth_ack']=dict(status='paused',reason='growth_stream_owner_busy')
                else:
                    reply['growth_ack']=answer[0] if done.wait(.5) else dict(status='paused',reason='growth_stream_owner_pending')
        return reply

    def _serve(self):
        while not self.stopped.is_set():
            try:connection,_=self.listener.accept()
            except socket.timeout:continue
            except OSError:break
            with connection:
                connection.settimeout(.25)
                try:
                    peer,request=receive_peer_frame(connection,self.keys)
                    try:response=self._reply(peer,request)
                    except (Rejected,KeyError,TypeError,ValueError) as exc:response=dict(error=str(exc))
                    send_frame(connection,response,self.keys[peer])
                except (OSError,ValueError,Rejected):pass

    def _request(self, peer, local, generation, started):
        nonce=secrets.token_hex(16);value=None;reason=None;coordination=None;growth_ack=None;handover=None;shared=None
        try:
            request=self._header(peer)|dict(challenge=nonce,observation=local)
            with self.lock:report=copy.deepcopy(self.growth_outgoing)
            if report is not None and report['target']==peer:request['growth_report']=report
            response=exchange(self.endpoints[peer],request,self.keys[peer],timeout=.75)
            expected=self._header(self.account)|dict(source=peer,challenge=nonce)
            if not isinstance(response,dict) or any(response.get(k)!=v for k,v in expected.items()):
                raise Rejected('identity_response_binding_or_challenge_mismatch')
            value=response.get('observation');self._pair(peer,local,value)
            coordination=response.get('coordination')
            growth_ack=response.get('growth_ack')
            handover=response.get('growth_handover')
            shared=response.get('shared_growth')
        except (OSError,ValueError,Rejected,KeyError,TypeError) as exc:reason=str(exc);value=None
        finally:
            with self.lock:
                self.pending.discard(peer)
                if not self.stopped.is_set() and generation==self.generation:
                    self.results[peer]=dict(value=value,reason=reason,started=started,coordination=coordination,growth_ack=growth_ack,handover=handover,shared=shared)

    def poll(self, runtime):
        """Call from the runtime owner loop; never reads game memory off-thread."""
        now=self.clock()
        try:
            local=observe(runtime);_validate(local,self.account)
            from .reward_team import sample as reward_sample,apply as reward_apply
            local['reward_support']=reward_sample(runtime)
            if self.native_mainline and not getattr(runtime,'shared_loop',None):
                from .shared_native_loop import SharedNativeLoop
                runtime.rules.snapshot(runtime.ingress.run,runtime.ingress.players[runtime.account])
                SharedNativeLoop._supported((runtime.rules.state or {}).get('weapons',{}))
        except (RuntimeError,OSError,KeyError,TypeError,ValueError) as exc:
            with self.lock:
                self.local=None;self.results.clear();self.growth_receipts.clear();self.generation+=1
                self.growth_outgoing=None
                self.handover_offer=None
                if self.binding:self.binding.pause();self.coordination=copy.deepcopy(self.binding.offer)
            if self.growth:self.growth.pause(str(exc));self._drain_growth()
            from .reward_team import apply as reward_apply
            reward_apply(runtime,None,[],False)
            return dict(status='unavailable',reason=str(exc),observation_only=True,gameplay_authorized=False)
        with self.lock:
            if self.local is None or _scope(self.local)!=_scope(local):
                self.generation+=1;self.results.clear();self.growth_receipts.clear()
                self.growth_outgoing=None
                self.handover_offer=None
                if self.binding:self.binding.pause();self.coordination=copy.deepcopy(self.binding.offer)
            self.local=local;self.sampled=now
            if now>=self.next_poll:
                self.next_poll=now+.5
                self.workers=[w for w in self.workers if w.is_alive()]
                for peer in self.keys:
                    if peer in self.pending:continue
                    self.pending.add(peer)
                    worker=threading.Thread(target=self._request,args=(peer,copy.deepcopy(local),self.generation,now),daemon=True)
                    self.workers.append(worker);worker.start()
            rows=copy.deepcopy(self.results)
        observations=[local];problems={}
        for peer in self.keys:
            row=rows.get(peer)
            if not row or not 0 <= now-row['started'] < MAX_AGE:problems[peer]='identity_peer_response_expired'
            elif row['value'] is None:problems[peer]=row['reason']
            else:observations.append(row['value'])
        if not problems:
            keys={p['local_key'] for p in observations}
            if len(keys)!=len(self.keys)+1 or any(_validate(p,p['account'])!=keys for p in observations):
                problems['team']='identity_complete_roster_mismatch'
        result=dict(status='waiting' if problems else 'live_observations_matched',problems=problems,
                    observation_only=True,gameplay_authorized=False)
        if not problems:
            result['players']=[{k:p[k] for k in ('account','local_key','local_run','process_started','lifecycle_epoch','boundary_sequence')} for p in observations]
            result['native_session']=local['native_session']
        if self.binding:
            offers={peer:row.get('coordination') for peer,row in rows.items()}
            expires=min([now+MAX_AGE]+[row['started']+MAX_AGE for row in rows.values()])
            result['coordination']=self.binding.advance(result,offers,expires=expires)
            with self.lock:self.coordination=copy.deepcopy(self.binding.offer)
        from .reward_team import confirmed_subset
        current=self.binding.current()if self.binding else None
        with self.lock:
            if current:self.reward_binding=copy.deepcopy(current)
            reward_binding=copy.deepcopy(self.reward_binding)
        native_keys={m['key']for m in local['members']}|{local['local_key']}
        reward_observations=[local]+[row['value']for row in rows.values()if row.get('value')is not None and 0<=now-row['started']<MAX_AGE and row['value']['local_key']in native_keys]
        result['ququ']=reward_apply(runtime,local.get('reward_support'),[p.get('reward_support')for p in reward_observations[1:]],confirmed_subset(reward_binding,reward_observations))
        if self.growth:
            self.growth.bind(self.binding.current())
            self._drain_growth()
            if self.growth.binding is not None:
                try:
                    row=rows.get(self.growth.binding['authority'])
                    if row and row['value'] is not None:self.growth.acknowledge(row.get('growth_ack'))
                    self.handover.advance(runtime,{peer:row.get('handover') for peer,row in rows.items()})
                    request=self.handover._request()
                    if request and request['phase']=='shared-rules' and row and row['value'] is not None:
                        self.shared_growth.receive_result(row.get('shared'))
                    if not request or request['phase']!='shared-rules':self.growth.capture(runtime)
                    # Local authority delivery has no socket hop, including a
                    # persisted unacknowledged checkpoint after helper restart.
                    if self.account==self.growth.binding['authority']:
                        for envelope in self.growth.pending():self.growth.acknowledge(self.growth.accept(self.account,envelope))
                    if self.native_mainline:self._advance_native_mainline(runtime)
                except (RuntimeError,OSError,KeyError,TypeError,ValueError,AttributeError) as exc:
                    self.growth.latest=dict(status='paused',reason=str(exc),archive_only=True,gameplay_authorized=False)
            with self.lock:
                self.growth_outgoing=self.growth.outgoing()
                self.handover_offer=copy.deepcopy(self.handover.offer) if self.growth.binding else None
                self.shared_results=self.shared_growth.outgoing_results()
            if self.growth.binding and self.account==self.growth.binding['authority'] and self.shared_results.get(self.account):
                self.shared_growth.receive_result(self.shared_results[self.account])
            result['growth_forwarding']=copy.deepcopy(self.growth.latest)
            result['growth_handover']=copy.deepcopy(self.handover_offer)
            result['shared_growth']=copy.deepcopy(self.shared_growth.latest())
            if self.native_mainline:
                result['native_mainline']=copy.deepcopy(self.native_status)
                loop=getattr(runtime,'shared_loop',None)
                result['gameplay_authorized']=bool(loop and loop.current())
                result['observation_only']=not result['gameplay_authorized']
        return result

    def _advance_native_mainline(self,runtime):
        """Opt-in weapon mainline; ordinary profiles keep local execution."""
        from .shared_native_loop import SharedNativeLoop
        self.native_status=dict(status='waiting',gameplay_authorized=False)
        request=self.handover._request()
        if self.account==self.growth.binding['authority']:
            if not request:
                SharedNativeLoop._supported(runtime.rules.state['weapons'])
                self.begin_growth_handover();return
            if request['phase'] in ('stopping','ready','shared-rules'):
                if self.native_core is None:
                    from gameplay_core import GameplayCore
                    original=getattr(getattr(runtime,'shared_loop',None),'original',runtime.rules)
                    path=Path(self.growth.store.db.execute('PRAGMA database_list').fetchone()[2]).with_name('team-shared-rules.sqlite')
                    self.native_core=GameplayCore(path,config=original.config,archetype_descriptors=original.descriptors,randbelow=original.randbelow)
                try:
                    if request['phase']=='stopping':self.prepare_growth_handover(self.native_core)
                    if self.shared_growth.core is None or self.shared_growth.active_run!=self.growth.binding['run']:
                        self.activate_shared_growth(self.native_core)
                except Rejected as exc:
                    if str(exc) not in ('handover_stops_or_final_archives_pending','handover_current_team_required','handover_current_members_required'):raise
                    self.native_status['reason']=str(exc);return
        request=self.handover._request()
        if request and request['phase']=='shared-rules':
            loop=self.attach_shared_native(runtime)
            self.native_status=dict(status='native_loop_attached',gameplay_authorized=True,scope='all-defined-affixes',families=list(loop.FAMILIES),revision=loop.revision)

    def retire_native_run(self):
        """Owner-thread retirement after a verified native run boundary."""
        with self.lock:
            self.generation+=1;self.local=None;self.results.clear();self.growth_receipts.clear()
            self.growth_outgoing=None;self.handover_offer=None;self.shared_results={}
            if self.binding:self.binding.pause();self.coordination=copy.deepcopy(self.binding.offer)
        if self.growth:self.growth.pause('native_expedition_retired')
        if self.shared_growth:self.shared_growth.core=None;self.shared_growth.active_run=None
        self.native_status=dict(status='waiting',reason='next_native_expedition',gameplay_authorized=False)

    def begin_growth_handover(self):
        """Explicit development entry; never enabled by ordinary polling."""
        self._current_handover_offers()
        return self.handover.begin()

    def cancel_growth_handover(self):
        self._current_handover_offers()
        return self.handover.cancel()

    def prepare_growth_handover(self,core):
        return self.handover.prepare(core,self._current_handover_offers())

    def activate_shared_growth(self,core):
        return self.shared_growth.activate(core,self._current_handover_offers())

    def submit_shared_growth(self,batch_id,events):
        self._current_handover_offers()
        return self.shared_growth.submit(batch_id,events)

    def attach_shared_native(self,runtime):
        self._current_handover_offers()
        from .shared_native_loop import SharedNativeLoop
        if getattr(runtime,'shared_loop',None):return runtime.shared_loop
        return SharedNativeLoop(runtime,self)

    def _current_handover_offers(self):
        if not self.handover or not self.binding.current() or self.growth.binding!=self.binding.current():
            raise Rejected('handover_current_team_required')
        now=self.clock()
        with self.lock:rows=copy.deepcopy(self.results)
        if any(peer not in rows or rows[peer]['value'] is None or not 0<=now-rows[peer]['started']<MAX_AGE for peer in self.keys):
            raise Rejected('handover_current_members_required')
        return {peer:row.get('handover') for peer,row in rows.items()}

    def _drain_growth(self):
        # Only the owner loop can touch journals. Socket workers wait for a
        # durable receipt; timing out is harmless because the envelope retries.
        while True:
            try:peer,envelope,done,answer=self.growth_incoming.get_nowait()
            except queue.Empty:return
            try:
                receipt=self.growth.accept(peer,envelope);answer.append(receipt)
                with self.lock:self.growth_receipts[peer]=(canonical(envelope),copy.deepcopy(receipt))
            except (RuntimeError,KeyError,TypeError,ValueError) as exc:
                failure=dict(status='paused',reason=str(exc));answer.append(failure)
                self.growth.latest=dict(failure,source=peer,gameplay_authorized=False)
            finally:done.set()

    def close(self):
        self.stopped.set();self.listener.close();self.server.join(1)
        for worker in self.workers:worker.join(1)
        with self.lock:
            self.local=None;self.results.clear();self.coordination=None
            if self.binding:self.binding.pause()
        if self.growth:self.growth.pause('service_closed');self._drain_growth()
        if self.native_core:self.native_core.close();self.native_core=None
