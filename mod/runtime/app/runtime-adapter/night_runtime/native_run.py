"""Actual RPC20/21 boundaries -> B's durable run journal -> existing ingress.

The native source never accepts a run ID or external semantic assertion.
Successful actual save loads in expedition mode continue the registered active
run in the same actual account/save namespace. This covers normal mod-managed
quit/crash/reload; manual save replacement/rollback and out-of-mod play are not
supported continuity routes. Unknown loads never originate a UUID.
Actor admission, item bindings and gameplay application remain separate.
"""
import json
from .backend import Unavailable,Stale
from .launch_origin import save_namespace
from .protocol import Rejected,canonical
from .run_lifecycle import RunLifecycle
from .lifecycle_journal import read_journals


class NativeRunIngress:
    def __init__(self,runtime,*,profile='vanilla'):
        self.r=runtime;self.lifecycle=RunLifecycle(runtime.store);self.profile=profile
        if profile not in runtime.bridge.contract.config['delivery']['profiles']:raise Rejected('unknown_solo_profile')
        self.scope=None;self.reason='native_run_boundary_not_observed';self.source_observed=False

    def _get(self,key):
        row=self.r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else None

    def _put(self,key,value):
        self.r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,canonical(value)))

    def _session(self,binding):
        r=self.r;run=binding['run_id'];r.account=binding['account']
        r.ingress.verified_hooks=frozenset(('session.start','session.end','weapon.acquired','weapon.upgraded'))
        r.backend.game_events=r.ingress.verified_hooks
        session=r.ingress.start('session:'+run,'party:'+run,[r.account],evidence='verified_hook',domain_run_id=run)
        event=r.ingress.event('session.start',r.account,{'profile':self.profile,'players':[session['players'][r.account]]},
                              time_ms=0,event_token='managed-session-start',evidence='verified_hook')
        from .team_growth_handover import fence
        if fence(r.store,run):
            # Recover source identity after helper restart, without reducing or
            # reapplying the already committed session-start event.
            saved=r.store.db.execute('SELECT body,result FROM events WHERE id=?',(event['id'],)).fetchone()
            if not saved or saved['body']!=canonical(event) or saved['result'] is None:
                raise Rejected('handover_committed_session_missing')
        else:r.bridge.handle_event(event)

    def clock(self,observed_ms,binding=None):
        binding=binding or self.scope
        if not binding or observed_ms<binding['clock_origin_ms']:raise Unavailable('native_run_clock_unavailable')
        return binding['clock_base']+observed_ms-binding['clock_origin_ms']

    def validate_current(self,life):
        scope=self.scope
        if (not scope or (life['epoch'],life['process_started'],life['last_sequence'])!=
            (scope['epoch'],scope['process_started'],scope['last_sequence']) or not life['tracking'] or
            life['source_lost'] or not life['current_readable'] or life['current_mode']!=2):
            raise Stale('native_run_scope_changed')

    def _boundary(self,event,packet,namespace,binding):
        r=self.r;kind={1:'start',2:'continue',3:'end'}.get(event['kind'])
        if not kind:return binding
        if event['state']!=1 or event['reason'] or event['steam_id']!=packet['steam_id'] or not event['call_id'] or not 0<=event['entry_ms']<=event['observed_ms']<=packet['read_ms']:
            raise Unavailable('native_run_boundary_incomplete')
        if ((kind=='start' and not (event['source_kind']==16 and event['mode_before'] in (0,1,3) and event['mode_after']==2)) or
            (kind=='end' and not (event['source_kind']==16 and event['mode_before']==2 and event['mode_after']==0)) or
            (kind=='continue' and not (event['source_kind']==17 and event['mode_after']==2))):raise Rejected('native_run_boundary_mismatch')
        ident=str(packet['process_started'])+':'+str(packet['epoch'])+':'+str(event['call_id'])
        key='native-run-plan:'+ident;plan=self._get(key)
        actual={'kind':kind,'account':namespace['account'],'save_namespace':namespace['save_namespace'],'boundary_id':'native:'+ident}
        if plan:
            if plan['actual']!=actual or plan['event']!=event:raise Rejected('native_run_boundary_collision')
        else:
            args={};current=self.lifecycle.current(actual['account'],actual['save_namespace'])
            if kind=='start':
                if current:args['expected_previous_run']=current['run_id']
            elif kind=='continue':
                if not current:
                    self.reason='native_resume_without_registered_active_run';return None
                args['run_id']=current['run_id']
            else:
                if (not binding or not current or binding['run_id']!=current['run_id'] or
                    binding['account']!=actual['account'] or binding['save_namespace']!=actual['save_namespace']):
                    self.reason='native_end_without_observed_run_binding';return None
                args['run_id']=binding['run_id']
            plan={'actual':actual,'args':args,'event':event};self._put(key,plan)
        result=self.lifecycle.apply(**actual,**plan['args'])
        shared=getattr(r,'shared_loop',None)
        if shared and (kind=='end' and binding and binding['run_id']==shared.scope[0] or
                       kind=='start' and result['run_id']!=shared.scope[0]):
            shared.retire(dict(kind=kind,run=result['run_id'],boundary_id=ident))
        if kind=='end':
            if binding:
                self._session(binding)
                end=r.ingress.event('session.end',r.account,{'reason':'native-return-to-lobby'},time_ms=self.clock(event['observed_ms'],binding),
                                    event_token='native-boundary:'+ident,evidence='verified_hook')
                from .team_growth_handover import fence
                if not fence(r.store,binding['run_id']):r.bridge.handle_event(end)
            self.reason='native_run_ended';return None
        if result['state']!='active':self.reason='native_boundary_run_already_ended';return None
        if kind=='start':self._put('native-run-history-floor:'+actual['save_namespace'],[packet['process_started'],packet['epoch']])
        if (kind=='continue' and binding and binding['run_id']==result['run_id'] and
            (binding['process_started'],binding['epoch'])==(packet['process_started'],packet['epoch'])):
            # Same-source reload keeps the run's original receipt boundary and
            # clock mapping, including receipts not yet consumed at reload.
            binding=dict(binding,boundary_sequence=event['sequence'])
            self._session(binding);self.reason=None;return binding
        clock=self._get('run-clock:'+result['run_id']) or 0
        binding={'run_id':result['run_id'],'account':actual['account'],'save_namespace':actual['save_namespace'],
                 'clock_origin_ms':event['observed_ms'],'clock_base':0 if kind=='start' else clock,
                 'boundary_sequence':event['sequence'],'process_started':packet['process_started'],'epoch':packet['epoch'],
                 'creation_start_ms':event['entry_ms'] if kind=='start' else None,'fresh_call_id':event['call_id'] if kind=='start' else None}
        self._session(binding);self.reason=None;return binding

    def _recover(self,packet,origin,namespace,saved):
        current=(packet['process_started'],packet['epoch'])
        journal=read_journals(origin,namespace,current,fresh=True)[0][0]
        if journal['last_sequence']<packet['last_sequence']:raise Unavailable('native_lifecycle_journal_behind_source')
        if any(e['kind']==1 and saved['cursor']<e['sequence']<=packet['last_sequence'] for e in journal['events']):return
        floor=self._get('native-run-history-floor:'+namespace['save_namespace']);proven=False
        for prior,ns in read_journals(origin,namespace,current,floor):
            if (prior['process_started'],prior['epoch'])==current:continue
            key='native-run-source:'+str(prior['process_started'])+':'+str(prior['epoch'])
            state=self._get(key) or {'cursor':0,'binding':None};cursor=state['cursor'];binding=state['binding']
            if cursor<prior['first_sequence']-1:raise Unavailable('native_lifecycle_recovery_history_gap')
            for event in prior['events']:
                if event['sequence']<=cursor:continue
                if event['sequence']!=cursor+1:raise Rejected('native_lifecycle_recovery_sequence_gap')
                binding=self._boundary(event,prior,ns,binding);cursor=event['sequence']
                self._put(key,{'cursor':cursor,'binding':binding})
            active=self.lifecycle.current(namespace['account'],namespace['save_namespace'])
            if binding and active and binding['run_id']==active['run_id']:proven=True
        if not saved['binding'] and self.lifecycle.current(namespace['account'],namespace['save_namespace']) and not proven:
            raise Unavailable('native_lifecycle_prior_source_not_confirmed')

    def poll(self):
        r=self.r;client=r.backend.client;self.scope=None
        reader=getattr(client,'lifecycle_events',None)
        if reader is None:raise Unavailable('resident_lifecycle_source_unsupported')
        packet=reader()
        if packet['source_enabled'] or packet['last_sequence']:self.source_observed=True
        if not packet['source_enabled'] or not packet['tracking']:raise Unavailable('native_lifecycle_source_inactive')
        if packet['process_started']!=r.info['process_started']:raise Stale('native_lifecycle_process_changed')
        if packet['source_lost']:raise Unavailable('native_lifecycle_source_lost')
        origin=client.launch_origin();namespace=save_namespace(origin,packet['process_started'],packet['steam_id'])
        key='native-run-source:'+str(packet['process_started'])+':'+str(packet['epoch'])
        saved=self._get(key) or {'cursor':0,'binding':None};cursor=saved['cursor'];binding=saved['binding']
        self._recover(packet,origin,namespace,saved)
        if cursor<packet['first_sequence']-1:raise Unavailable('native_lifecycle_history_gap')
        if binding and (binding['account'],binding['save_namespace'])!=(namespace['account'],namespace['save_namespace']):raise Stale('native_run_namespace_changed')
        last=packet['last_sequence']
        for _ in range(8):
            page=client.lifecycle_events(cursor)
            if (page['epoch'],page['process_started'],page['steam_id'])!=(packet['epoch'],packet['process_started'],packet['steam_id']):raise Stale('native_lifecycle_scope_changed')
            if page['source_lost'] or not page['tracking'] or cursor<page['first_sequence']-1:raise Unavailable('native_lifecycle_history_gap')
            for event in page['events']:
                if event['sequence']>last:break
                if event['sequence']!=cursor+1:raise Rejected('native_lifecycle_sequence_gap')
                binding=self._boundary(event,page,namespace,binding);cursor=event['sequence']
                self._put(key,{'cursor':cursor,'binding':binding})
            if cursor>=last:break
            if not page['events']:raise Unavailable('native_lifecycle_page_missing')
        else:raise Unavailable('native_lifecycle_backlog_exceeds_step')
        if page['last_sequence']!=last:raise Unavailable('native_lifecycle_advanced_during_poll')
        if not binding:raise Unavailable(self.reason or 'native_run_boundary_not_observed')
        current=self.lifecycle.current(namespace['account'],namespace['save_namespace'])
        if not current or current['run_id']!=binding['run_id']:raise Stale('native_run_journal_changed')
        if not page['current_readable'] or page['current_mode']!=2:raise Unavailable('native_run_current_mode_unavailable')
        self._session(binding);self.scope=dict(binding,save_path=namespace['save_path'],read_ms=page['read_ms'],last_sequence=page['last_sequence'])
        clock=self.clock(page['read_ms']);old=self._get('run-clock:'+binding['run_id']) or 0
        flask_reader=getattr(client,'flask_packet',None)
        flask=flask_reader()if flask_reader else None
        # A newly observed receipt must be reduced before this poll's later
        # wall-clock sample. Preserve the previous monotonic fence; neither an
        # expired receipt nor an event behind that fence gets a debit window.
        rune_reader=getattr(client,'rune_proc_packet',None)
        rune=rune_reader()if rune_reader else None
        growth_reader=getattr(client,'growth_packet',None)
        growth=growth_reader()if growth_reader else None
        pending=any(p and p.get('enabled') and p.get('ready') and not p.get('lost') and
            p.get('process_started')==packet['process_started'] and any(
                old<=self.clock(e['returned_ms']) and 0<=p['read_ms']-e['returned_ms']<2500 for e in p.get('records',[]))for p in (flask,rune,growth))
        if not pending:self._put('run-clock:'+binding['run_id'],max(old,clock))
        return self.scope
