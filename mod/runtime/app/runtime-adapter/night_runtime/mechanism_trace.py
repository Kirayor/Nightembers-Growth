"""Passive parry/grace records on the gameplay owner's existing connection."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from .grace_observation import sample
from .parry_observations import describe


class MechanismTrace:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.output = path.open('a', encoding='utf-8')
        self.process = None
        self.cursor = 0
        self.grace = None
        self.error = None
        self.write(dict(kind='mechanism-trace-start'))

    def write(self, row):
        self.output.write(json.dumps(dict(row, observation_only=True, canonical_events=False,
            captured_at_utc=datetime.now(timezone.utc).isoformat()), ensure_ascii=False, separators=(',', ':')) + '\n')
        self.output.flush()

    def poll(self, runtime, telemetry):
        if self.output is None:
            return
        try:
            self._poll(runtime, telemetry)
            self.error = None
        except Exception as exc:
            # Observation failure cannot interrupt growth or consume its events.
            reason = str(exc)
            if reason != self.error:
                self.error = reason
                try:
                    self.write(dict(kind='mechanism-trace-unavailable', reason=reason))
                except OSError:
                    self.close()
                    print('Mechanism trace disabled: ' + reason, file=sys.stderr, flush=True)

    def _poll(self, runtime, telemetry):
        client = runtime.backend.client
        process = (runtime.info or {}).get('process_started')
        if client is None or not process:
            return
        client.lineage_results(0xffffffffffffffff)
        header = client.lineage_capture_status
        last = header['last_sequence']
        if self.process != process:
            self.process, self.cursor, self.grace = process, last, None
            self.write(dict(kind='mechanism-trace-window', process_started=process, observing_after_sequence=last))
        if self.cursor > last:
            raise RuntimeError('mechanism_trace_sequence_rewound')
        for _ in range(8):
            if self.cursor >= last:
                break
            records = client.lineage_results(self.cursor)
            page = client.lineage_capture_status
            if page['first_sequence'] > self.cursor + 1:
                self.write(dict(kind='mechanism-trace-gap', process_started=process,
                                expected=self.cursor + 1, first=page['first_sequence']))
                self.cursor = page['first_sequence'] - 1
            if not records:
                raise RuntimeError('mechanism_trace_page_missing')
            for record in records:
                if record['sequence'] > last:
                    break
                if record['sequence'] != self.cursor + 1:
                    raise RuntimeError('mechanism_trace_sequence_gap')
                if record['entry']['kind'] == 30:
                    self.write(dict(kind='native-parry-observation', process_started=process,
                                    description=describe(record), raw=record))
                self.cursor = record['sequence']
        row = sample(runtime, telemetry)
        native = row.get('native') or {}
        # Keep every state/count/scope change, without four identical rows/sec.
        signature = (row.get('scope'), row.get('status'), row.get('reason'), row.get('scope_match'),
                     {k: v for k, v in native.items() if k != 'read_ms'})
        if signature != self.grace:
            self.write(row)
            self.grace = signature

    def close(self):
        if self.output is not None:
            try:
                self.output.close()
            except OSError:
                pass
            finally:
                self.output = None
