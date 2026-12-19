"""Correlate local accounts, native connection keys and local run evidence.

Snapshots and paired-file reviews remain observations. They neither choose a
team authority nor authorize a gameplay event. Machine clocks are never compared.
"""
import argparse
import copy
import json
from pathlib import Path
import sys
import time
import uuid

from .backend import Unavailable
from .protocol import canonical


def observe(runtime):
    client = runtime.backend.client
    if client is None or not runtime.info:raise Unavailable('team_identity_not_connected')
    native = runtime.native_run
    scope = copy.deepcopy(native.scope) if native else None
    if not scope or scope.get('semantics', 'expedition') != 'expedition':
        raise Unavailable('team_identity_requires_current_expedition')
    if runtime.native_run_reason:raise Unavailable(runtime.native_run_reason)
    before = client.lifecycle_events()
    native.validate_current(before)
    packet = client.team_observation()
    after = client.lifecycle_events()
    native.validate_current(after)
    process = runtime.info['process_started']
    if (not packet.get('readable') or not packet.get('available') or packet.get('reason') or
            packet.get('process_started') != process or scope['process_started'] != process or
            packet.get('steam_id') != before['steam_id'] or before['steam_id'] != after['steam_id'] or
            scope['account'] != 'account:steam:' + str(packet.get('steam_id'))):
        raise Unavailable('team_identity_source_or_account_unavailable')
    if (not before['read_ms'] <= packet['read_ms'] <= after['read_ms'] or
            after['read_ms'] - before['read_ms'] >= 2500 or not packet.get('local_key') or not packet.get('session_id')):
        raise Unavailable('team_identity_transition_or_session_unavailable')
    members = packet['members'];keys = [m['key'] for m in members]
    if any(type(k) is not int or k <= 0 for k in keys) or len(keys) != len(set(keys)):
        raise Unavailable('team_identity_record_keys_ambiguous')
    # A local connection need not be repeated in the remote-record vector.
    return dict(status='observed', account=scope['account'], local_run=scope['run_id'],
        process_started=process, lifecycle_epoch=scope['epoch'], boundary_sequence=scope['boundary_sequence'],
        last_sequence=after['last_sequence'], read_ms=packet['read_ms'],
        local_key=packet['local_key'], native_session=packet['session_id'], members=copy.deepcopy(members),
        observation_only=True, gameplay_authorized=False)


class IdentityTrace:
    """Optional same-connection trace. Output failure cannot stop gameplay."""
    def __init__(self, path, *, clock=time.monotonic):
        self.path = Path(path);self.clock = clock;self.next_poll = 0;self.last_write = 0
        self.session = str(uuid.uuid4());self.sequence = 0;self.previous = None
        self.stream = None;self.disabled = False

    def _disable(self, exc):
        self.disabled = True
        try:print('Team identity trace disabled: ' + str(exc), file=sys.stderr)
        except Exception:pass
        if self.stream is not None:
            try:self.stream.close()
            except Exception:pass
        self.stream = None

    def poll(self, runtime):
        now = self.clock()
        if self.disabled or now < self.next_poll:return
        self.next_poll = now + 1
        try:value = observe(runtime)
        except Exception as exc:
            # Invalidate the latest observation on disconnect, transition or
            # unsupported sources. Never repeat a previous run as current.
            value = dict(status='unavailable', reason=str(exc), observation_only=True, gameplay_authorized=False)
        stable = {k:v for k,v in value.items() if k != 'read_ms'}
        if stable == self.previous and now - self.last_write < 10:return
        try:
            if self.stream is None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.stream = self.path.open('a', encoding='utf-8')
            self.sequence += 1
            row = dict(kind='native-team-identity', capture_session=self.session, sequence=self.sequence, **value)
            self.stream.write(canonical(row) + '\n');self.stream.flush()
            self.previous = stable;self.last_write = now
        except Exception as exc:self._disable(exc)

    def close(self):
        if self.stream is None:return
        try:
            self.sequence += 1
            self.stream.write(canonical(dict(kind='native-team-identity', capture_session=self.session,
                sequence=self.sequence, status='closed', observation_only=True, gameplay_authorized=False)) + '\n')
            self.stream.close();self.stream = None
        except Exception as exc:self._disable(exc)


def review(paths):
    """Compare latest capture sessions, without certifying simultaneous presence."""
    if not 2 <= len(paths) <= 3:raise ValueError('provide two or three player trace files')
    observations = [];closed = []
    for path in paths:
        latest = None;session = None;sequence = 0;ended = False;seen = set()
        with Path(path).open(encoding='utf-8') as stream:
            for line in stream:
                row = json.loads(line)
                if row.get('kind') != 'native-team-identity':raise ValueError('unexpected identity trace record')
                if row.get('observation_only') is not True or row.get('gameplay_authorized') is not False:
                    raise ValueError('identity trace must remain observation-only')
                current = row.get('capture_session')
                if not isinstance(current, str) or not current:raise ValueError('identity trace session missing')
                if current != session:
                    if current in seen:raise ValueError('identity capture session repeated')
                    seen.add(current);session = current;sequence = 0;latest = None;ended = False
                if ended or row.get('sequence') != sequence + 1:raise ValueError('identity trace sequence gap')
                sequence += 1
                if row['status'] == 'closed':ended = True
                else:latest = row
        if not latest or latest['status'] != 'observed':
            return dict(status='incomplete', reason='latest_capture_has_no_current_observation',
                        observation_only=True, gameplay_authorized=False)
        observations.append(latest);closed.append(ended)
    accounts = [p['account'] for p in observations];keys = [p['local_key'] for p in observations]
    reason = None
    if len(set(accounts)) != len(accounts):reason = 'duplicate_account'
    elif len(set(keys)) != len(keys):reason = 'duplicate_local_connection'
    elif len({p['native_session'] for p in observations}) != 1:reason = 'different_native_sessions'
    elif any(set(m['key'] for m in p['members']) | {p['local_key']} != set(keys) for p in observations):
        reason = 'mutual_record_membership_not_observed'
    if reason:return dict(status='mismatch', reason=reason, observation_only=True, gameplay_authorized=False)
    return dict(status='corroborated_observations', observation_only=True, gameplay_authorized=False,
        native_session=observations[0]['native_session'], captures_closed=closed,
        players=[{k:p[k] for k in ('account', 'local_key', 'local_run', 'process_started', 'lifecycle_epoch', 'boundary_sequence')}
                 for p in observations],
        pending=['simultaneous live peer verification', 'shared run and authority binding', 'transition and reconnect coverage'])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('traces', type=Path, nargs='+')
    args = parser.parse_args(argv)
    print(json.dumps(review(args.traces), ensure_ascii=False, indent=2))


if __name__ == '__main__':main()
