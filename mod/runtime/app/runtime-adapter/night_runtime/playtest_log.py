"""Small, shareable log of gameplay observations and selected native receipts."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import sys
import time


def code(value):
    if value is None:
        return None
    text = str(value).split(':', 1)[0]
    return text if re.fullmatch(r'[a-zA-Z_][a-zA-Z_0-9.-]{0,80}', text) and not re.search(r'\d{7}', text) else 'unclassified'


class PlaytestLog:
    def __init__(self, directory, mode, rules_db):
        now = datetime.now(timezone.utc)
        self.path = Path(directory) / (now.strftime('%Y%m%d-%H%M%S-%fZ') + '.jsonl')
        self.log_stem=self.path.stem;self.log_part=0;self.next_cleanup=0
        self.db = rules_db
        self.cursor = self.db.execute('SELECT COALESCE(MAX(ordinal),0) FROM core_events').fetchone()[0]
        self.last = None
        self.next_sample = 0
        self.heartbeat = 0
        self.disabled = False
        self.last_ack = None
        self.write(dict(kind='start', build='Nightembers-Growth-1.0.0-rc1-r1',
                        mode=mode if mode in ('manager','redirector','seamless','solo-balance1','FirstDrop','FirstDropNegatives','Sample','Trial','Negatives','AllWeapons') else 'local'))

    def write(self, row):
        if self.disabled:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            from .test_retention import LOG_PART_BYTES,prune_logs
            if self.path.exists() and self.path.stat().st_size>=LOG_PART_BYTES:
                self.log_part+=1
                self.path=self.path.with_name(self.log_stem+'-'+str(self.log_part)+'.jsonl')
                self.next_cleanup=0
            with self.path.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(dict(utc=datetime.now(timezone.utc).isoformat(timespec='milliseconds'), **row),
                                        ensure_ascii=False, separators=(',', ':')) + '\n')
            now=time.monotonic()
            if now>=self.next_cleanup:
                self.next_cleanup=now+60
                try:prune_logs(self.path.parent,protected=(self.path,))
                except OSError as exc:print('Log cleanup deferred: '+type(exc).__name__,file=sys.stderr)
        except OSError as exc:
            self.disabled = True
            print('Playtest log unavailable: ' + type(exc).__name__, file=sys.stderr)

    def flask_trace(self, event, stage, **detail):
        # The native event uses Windows uptime. UTC and perf_counter have different origins.
        if self.disabled:return
        if stage=='processing':
            key=(event.get('process_started'),event['actor_epoch'],event['sequence'],event['call_id'])
            if getattr(self,'last_flask_processing',None)==key:return
            self.last_flask_processing=key
        if detail.get('reason'):detail['reason']=code(detail['reason'])
        from ctypes import windll, c_uint64
        clock = windll.kernel32.GetTickCount64
        clock.restype = c_uint64
        self.write(dict(kind='flask_trace', stage=stage, sequence=event['sequence'],
                        actor_epoch=event['actor_epoch'], elapsed_ms=int(clock())-event['returned_ms'], **detail))

    def receipt(self, intent, ack):
        payload = intent.get('payload', {})
        if intent.get('source_key') == 'special:team_rescue':
            detail = dict(effect='team_rescue', max_hp_rate=payload.get('fields', {}).get('maxHpRate'))
        elif intent.get('kind') == 'resource.delta' and payload.get('resource') == 'fp':
            detail = dict(effect='fp_delta', delta=payload.get('delta'))
        else:
            return
        key = (intent.get('id'), ack['status'], ack.get('reason'))
        if key != self.last_ack:
            self.write(dict(kind='receipt', operation=intent['kind'], status=ack['status'],
                            reason=code(ack.get('reason')), **detail))
            self.last_ack = key

    def sample(self, value):
        now = time.monotonic()
        if self.disabled or now < self.next_sample:
            return
        self.next_sample = now + 1
        try:
            end = self.db.execute('SELECT COALESCE(MAX(ordinal),0) FROM core_events').fetchone()[0]
            rows = self.db.execute("""SELECT time_ms,json_extract(input,'$.type') FROM core_events
                WHERE ordinal>? AND ordinal<=? AND json_extract(input,'$.type') IN
                ('session.start','session.end','player.rescued','player.died','flask.used') ORDER BY ordinal""",
                                   (self.cursor, end))
            for stamp, kind in rows:
                self.write(dict(kind='event', event=kind, run_ms=stamp))
            self.cursor = end
            resources = value.get('resources') or {}
            snapshot = {k:code(value.get(k)) for k in ('status','reason','execution_status','invite_rescue_sync','invite_transfer_sync')}
            ready_reason = value.get('production_reason')
            if type(ready_reason) is int:
                snapshot['production_reason'] = ready_reason
            trigger = value.get('native_growth_trigger') or {}
            if trigger:
                snapshot['growth_listener'] = {k: trigger.get(k) for k in ('ready', 'lost', 'last_sequence')}
                snapshot['growth_listener']['reason'] = code(trigger.get('reason'))
            snapshot['transfer_receipts']=value.get('transfer_receipts')
            for resource in ('hp','fp'):
                pair = resources.get(resource) or {}
                snapshot[resource] = {k:pair[k] for k in ('current','maximum') if type(pair.get(k)) is int}
            growth = value.get('item_growth') or {}
            snapshot['weapon_stacks'] = sorted(n for n in growth.values() if type(n) is int)
            snapshot['carried_costs'] = sorted(code(s['key']) for w in value.get('weapons') or []
                                               if isinstance(w,dict) and isinstance(s := (w.get('affix') or {}).get('special'),dict)
                                               and s.get('key') in ('flask_fp','team_rescue'))
            hud = value.get('growth_hud') or {}
            snapshot['hud_ready'] = hud.get('ready')
            snapshot['hud_requested_counts'] = {k:n for k,n in (hud.get('requested_counts') or {}).items()
                                               if code(k)==k and type(n) is int}
            snapshot['actor_epoch'] = value.get('actor_epoch')
            snapshot['item_diagnostics'] = item_diagnostics(value)
            if snapshot != self.last or now >= self.heartbeat:
                self.write(dict(kind='observation', **snapshot))
                self.last = snapshot
                self.heartbeat = now + 30
        except (sqlite3.Error, TypeError, AttributeError, ValueError) as exc:
            self.write(dict(kind='log_error', error=type(exc).__name__))
            self.next_sample = now + 30


def item_diagnostics(value):
    """Only reason codes and weapon IDs; no account, address, path or raw bytes."""
    result=[]
    for d in (value.get('runtime') or {}).get('diagnostics',[])[-8:]:
        if not isinstance(d,dict):continue
        reason=code(d.get('reason'))
        if reason is None:continue
        row={'reason':reason}
        for key in ('slot','definition','custom_id'):
            if type(d.get(key)) is int:row[key]=d[key]
        slots=d.get('attachments')
        if isinstance(slots,list) and len(slots)==3 and all(type(v) is int for v in slots):row['attachments']=slots
        if row not in result:result.append(row)
    return result
