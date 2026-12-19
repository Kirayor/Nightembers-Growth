"""Read native session topology alongside revival receipts; never admit a team."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import struct
import time

from .protocol import Rejected, canonical

HEADER = struct.Struct('<6I11Q')
MEMBER = struct.Struct('<Qii6s2x')
FIELDS = ('abi', 'available', 'readable', 'reason', 'count', 'semantic_ready',
          'process_started', 'read_ms', 'steam_id', 'network', 'identity',
          'online', 'online_inner', 'begin', 'end', 'local_key', 'session_id')


def decode(raw):
    if raw == struct.pack('<I', 3):
        return dict(available=False, readable=False, reason='native_team_observation_unsupported',
                    observation_only=True, semantic_ready=False, members=[])
    if len(raw) != HEADER.size + 64 * MEMBER.size:
        raise Rejected('native_team_observation_size')
    p = dict(zip(FIELDS, HEADER.unpack_from(raw)))
    if (p['abi'] != 1 or p['semantic_ready'] or p['available'] > 1 or p['readable'] > 1 or
            p['count'] > 64 or p['reason'] > 4 or
            p['readable'] and (not p['available'] or p['reason'] or not p['process_started'] or not p['steam_id'] or
                              p['end'] - p['begin'] != p['count'] * 0xf0)):
        raise Rejected('native_team_observation_invalid')
    p['members'] = []
    # Partial/failed snapshots cannot supply a member list, even if bytes exist.
    if p['readable']:
        for i in range(p['count']):
            key, index, record, flags = MEMBER.unpack_from(raw, HEADER.size + i * MEMBER.size)
            p['members'].append(dict(key=key, player_index=index, record_id=record, flags=list(flags)))
    p.update(observation_only=True, semantic_ready=False)
    return p


def collect(client, output, *, seconds=180, interval=.25):
    """One existing pipe; every revival retains its own call-time identity."""
    from .rescue_observations import describe
    bootstrap = client.bootstrap()
    process = bootstrap['process_started']
    after = 0
    deadline = time.monotonic() + seconds
    def save(value):
        output.write(canonical(value) + '\n');output.flush()
    save(dict(kind='source', bootstrap=bootstrap, canonical_events=False))
    while time.monotonic() < deadline:
        team = client.team_observation()
        if team.get('process_started') not in (None, process):
            raise Rejected('team_observation_process_changed')
        save(dict(kind='team_snapshot', raw=team))
        # A team snapshot is sampled now; do not assign it as the historical
        # party of a revival which may have happened before a transition.
        records = client.lineage_results(after)
        status = client.lineage_capture_status
        if status['first_sequence'] > after + 1:
            save(dict(kind='source_loss', expected=after + 1, first=status['first_sequence']))
        for record in records:
            if record['entry']['kind'] == 29:
                save(dict(kind='native_observation', description=describe(record), raw=record))
            after = record['sequence']
        if not status['tracking'] and after >= status['last_sequence']:
            break
        if after < status['last_sequence']:
            continue
        time.sleep(interval)
    save(dict(kind='finished', last_sequence=after, canonical_events=False))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pipe', required=True)
    p.add_argument('--expected-server-pid', type=int, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--seconds', type=int, default=180)
    a = p.parse_args()
    if not 1 <= a.seconds <= 900 or a.expected_server_pid <= 0:
        p.error('seconds must be 1..900 and PID positive')
    from .native_pipe import PipeClient
    with closing(PipeClient(a.pipe, expected_server_pid=a.expected_server_pid)) as client:
        with a.output.open('x', encoding='utf-8') as output:
            collect(client, output, seconds=a.seconds)
    print(json.dumps(dict(output=str(a.output.resolve()), canonical_events=0)))


if __name__ == '__main__':
    main()
