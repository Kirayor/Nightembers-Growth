"""Durable native revival consumption on the existing team service thread."""
import copy
import json

from .backend import Unavailable, Stale
from .protocol import Rejected, canonical
from .rescue_observations import describe


class SharedRevivalIngress:
    """Recipient-local revival records for both solo and shared action streams.

    The persisted key retains its existing shared-native name across handover.
    """
    kind=29
    state_prefix='shared-native-revival:'
    def __init__(self,runtime):self.r=runtime

    def eligible(self,record):
        observation=describe(record)
        return observation['native_hp_recovery'] and observation['local_recipient'] and observation['recipient_account']==self.r.account

    def _state(self):
        r=self.r;binding=r.native_run.scope;process=r.info['process_started']
        if binding['process_started']!=process:raise Stale('revival_native_process_changed')
        self.key=self.state_prefix+canonical([r.ingress.run,process])
        row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(self.key,)).fetchone()
        if row:
            state=json.loads(row[0])
            if state['clock']!=[binding['clock_origin_ms'],binding['clock_base']]:raise Stale('revival_source_clock_binding_changed')
            return state
        r.backend.client.lineage_results(0xffffffffffffffff)
        state=dict(cursor=r.backend.client.lineage_capture_status['last_sequence'],pending=None,
                   clock=[binding['clock_origin_ms'],binding['clock_base']])
        self._save(state);return state

    def _save(self,state):
        self.r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(self.key,canonical(state)))

    def peek(self):
        r=self.r
        if not getattr(r,'native_run',None) or not r.native_run.scope:return None
        state=self._state()
        for _ in range(4):
            if state['pending']:return state['pending']['return_ms']
            records=r.backend.client.lineage_results(state['cursor']);header=r.backend.client.lineage_capture_status
            if state['cursor']>header['last_sequence']:raise Stale('revival_native_sequence_rewound')
            if header['first_sequence']>state['cursor']+1:raise Unavailable('revival_native_records_lost')
            if not records and state['cursor']<header['last_sequence']:raise Unavailable('revival_native_page_missing')
            for record in records:
                if record['sequence']!=state['cursor']+1:raise Unavailable('revival_native_records_lost')
                if record['entry']['kind']==self.kind:
                    if self.eligible(record):
                        state['pending']=record;self._save(state);return record['return_ms']
                state['cursor']=record['sequence']
            self._save(state)
            if state['cursor']>=header['last_sequence']:return None
        raise Unavailable('revival_native_backlog_limit')

    def consume(self,limit=None):
        if self.peek() is None:return 0
        r=self.r;state=self._state();record=state['pending']
        # Admission uses the pinned capture record, HP recovery and capture-time
        # local account checks in Ingress, not polling-time actor guesses.
        r.ingress.verified_hooks=r.ingress.verified_hooks|{'player.rescued'}
        r.backend.game_events=r.backend.game_events|{'player.rescued'}
        event=r.ingress.native_revival(r.account,record,process_started=r.info['process_started'],
            run_binding=r.native_run.scope,evidence='verified_hook' if r.backend.origin=='game' else 'replay')
        r._bindings();r.bridge.handle_event(event)
        state.update(cursor=record['sequence'],pending=None);self._save(state)
        return 1


class NativeRevivalSource:
    def __init__(self, service, ingress, account, client, *, process_started, run_binding, evidence):
        self.service, self.ingress, self.account, self.client = service, ingress, account, client
        self.process = process_started
        self.binding = copy.deepcopy(run_binding)
        self.evidence = evidence
        self._check()
        self.key = 'team-native-revival:' + canonical([service.transport.run, service.transport.peer, account, self.process])
        row = service.bridge.store.db.execute('SELECT body FROM meta WHERE key=?', (self.key,)).fetchone()
        if row:
            state = json.loads(row[0])
            if state['binding'] != self.binding:
                raise Stale('revival_source_clock_binding_changed')
            self.cursor = state['cursor']
        else:
            # A first attachment starts a new capture window. Reattachment uses
            # the durable cursor, so a helper restart cannot discard its backlog.
            client.lineage_results(0xffffffffffffffff)
            self.cursor = client.lineage_capture_status['last_sequence']
            self._save(self.cursor)
        self.status = dict(status='ready', read_through_sequence=self.cursor, origin=service.origin)

    def _check(self):
        service, ingress = self.service, self.ingress
        service._thread()
        if service.stopped.is_set():
            raise Rejected('team_service_stopped')
        if (ingress.origin != service.origin or ingress.run != service.transport.run or
                ingress.team != service.transport.team or
                service.players.get(ingress.players.get(self.account)) != service.transport.peer):
            raise Rejected('revival_local_team_binding_mismatch')
        ingress.native_revival_scope(self.account, process_started=self.process,
                                     run_binding=self.binding, evidence=self.evidence)
        service._verify_member(service.transport.peer)
        if service.origin == 'game' and self.client is not service.bridge.backend.client:
            raise Rejected('revival_requires_existing_native_connection')
        if self.client.bootstrap()['process_started'] != self.process:
            raise Stale('revival_native_process_changed')

    def _save(self, cursor):
        self.service.bridge.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',
            (self.key, canonical(dict(binding=self.binding, cursor=cursor))))
        self.cursor = cursor

    def poll(self, *, page_limit=4):
        self._check()
        if type(page_limit) is not int or not 1 <= page_limit <= 32:
            raise ValueError('revival_source_page_limit')
        submitted = 0
        for _ in range(page_limit):
            records = self.client.lineage_results(self.cursor)
            header = self.client.lineage_capture_status
            if self.cursor > header['last_sequence']:
                raise Stale('revival_native_sequence_rewound')
            if header['first_sequence'] > self.cursor + 1:
                raise Unavailable('revival_native_records_lost')
            if not records and self.cursor < header['last_sequence']:
                raise Unavailable('revival_native_page_missing')
            for record in records:
                if record['sequence'] != self.cursor + 1:
                    raise Unavailable('revival_native_records_lost')
                if record['entry']['kind'] == 29:
                    observation = describe(record)
                    if observation['native_hp_recovery']:
                        # Unknown ownership or an old run must fail normal
                        # ingress validation, rather than silently losing a rescue.
                        result = self.service.submit_native_revival(self.ingress, self.account, record,
                            process_started=self.process, run_binding=self.binding, evidence=self.evidence)
                        if result.get('status') in ('rejected', 'unsupported', 'unavailable'):
                            raise Rejected('revival_team_submission:' + result.get('reason', result['status']))
                        # A follower may return paused after durably queuing its
                        # observation. The existing outbox owns network retries.
                        submitted += 1
                # If execution/queueing committed but this write fails, the
                # original native call ID deduplicates the next attempt.
                self._save(record['sequence'])
            if self.cursor >= header['last_sequence']:
                break
        self.status = dict(status='ready' if header['tracking'] else 'paused',
                           reason=None if header['tracking'] else 'native_capture_stopped',
                           read_through_sequence=self.cursor, submitted=submitted,
                           origin=self.service.origin)
        return dict(self.status)
