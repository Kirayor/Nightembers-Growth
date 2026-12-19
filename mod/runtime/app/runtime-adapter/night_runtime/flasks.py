"""Successful native healing-flask receipts, durable archive and B actions."""
import json
from .backend import Unavailable,Stale
from .protocol import canonical
from .kill_markers import project,event_hands

def equipment_matches(player, layout, actor_epoch, binding_epoch):
    slots=layout.get('equipment_slots')
    if slots is None or player.get('actor_epoch')!=actor_epoch or player.get('binding_epoch')!=binding_epoch:
        return False
    if slots!=player.get('equipment_slots') or layout['held_slots']!={k:player.get('slots',{}).get(k) for k in ('left','right')}:
        return False
    presence=player.get('equipment_presence')
    return isinstance(presence,dict) and {i for i,present in presence.items() if present}=={i for i in slots if i is not None}


class FlaskIngress:
    def __init__(self,runtime):self.r=runtime;self.reason=None

    def peek(self):
        r=self.r;packet=getattr(r.observed_source,'flask',None)
        if not packet or not packet.get('enabled') or not packet.get('ready') or packet.get('lost'):return None
        binding=r.backend.snapshot['actor'];scope=(r.info['process_started'],binding['key'],binding['epoch'])
        if tuple(packet[k]for k in ('process_started','actor_key','actor_epoch'))!=scope:return None
        prefix='native-flask:'+r.ingress.run+':'+str(scope[0])+':'+str(scope[2])+':'
        row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+'credited',)).fetchone();credited=int(row[0])if row else 0
        row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+'event:'+str(credited+1),)).fetchone()
        if row:return json.loads(row[0])['returned_ms']
        page=r.backend.client.flask_packet(credited)
        return page['records'][0]['returned_ms']if page['records']else None

    def consume(self,limit=None):
        r=self.r;packet=getattr(r.observed_source,'flask',None)
        if not packet or not packet.get('enabled'):return 0
        binding=r.backend.snapshot['actor'];scope=(r.info['process_started'],binding['key'],binding['epoch'])
        if tuple(packet[k]for k in ('process_started','actor_key','actor_epoch'))!=scope or not packet['ready'] or packet['lost']:
            self.reason='native_flask_scope_unavailable';return 0
        prefix='native-flask:'+r.ingress.run+':'+str(scope[0])+':'+str(scope[2])+':'
        # Follow poison/frost after the flask event using the existing observation.
        logger = getattr(getattr(r, 'bridge', None), 'playtest_log', None)
        sample = (packet.get('current') or {}).get('ailments') or {}
        if logger:
            for name in ('poison', 'frost'):
                value = sample.get(name) or {}
                if type(value.get('active')) is not bool or type(value.get('triggers')) is not int:
                    continue
                if not hasattr(self, 'ailment_states'):
                    self.ailment_states = {}
                state = (scope, value['triggers'], value['active'])
                if self.ailment_states.get(name) != state:
                    self.ailment_states[name] = state
                    logger.write(dict(kind='ailment_state', actor_epoch=scope[2], ailment=name,
                                      triggers=value['triggers'], active=value['active'],
                                      remaining=value.get('remaining'), threshold=value.get('threshold')))
        def number(key):
            row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+key,)).fetchone();return int(row[0])if row else 0
        cursor=number('archived');credited=number('credited')
        for _ in range(16):
            packet=r.backend.client.flask_packet(cursor)
            if tuple(packet[k]for k in ('process_started','actor_key','actor_epoch'))!=scope or not packet['ready'] or packet['lost']:raise Stale('native_flask_scope_changed')
            if cursor<packet['acknowledged']:raise Unavailable('native_flask_archive_missing')
            for event in packet['records']:
                if event['sequence']!=cursor+1:raise Unavailable('native_flask_history_gap')
                with r.store.transaction():
                    r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(prefix+'event:'+str(event['sequence']),canonical(event)))
                    cursor=event['sequence'];r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(prefix+'archived',str(cursor)))
            if cursor>packet['acknowledged']:
                status=r.backend.client.flask_acknowledge(process_started=scope[0],actor_epoch=scope[2],expected_ack=packet['acknowledged'],consumed=cursor)
                if status!=1:raise Unavailable('native_flask_archive_ack_pending')
            if cursor>=packet['last_sequence']:break
        else:raise Unavailable('native_flask_backlog_limit')
        processed=0
        for sequence in range(credited+1,cursor+1):
            row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+'event:'+str(sequence),)).fetchone()
            if not row:raise Unavailable('native_flask_durable_history_gap')
            event=json.loads(row[0]);stamp=r.native_run.clock(event['returned_ms'])
            # Never move a historical event to the current clock to debit it.
            clock=r.store.db.execute('SELECT body FROM meta WHERE key=?',('run-clock:'+r.ingress.run,)).fetchone()
            historical=(clock is not None and stamp<int(clock[0]))
            logger=getattr(r.bridge,'playtest_log',None) if hasattr(r,'bridge') else None
            if logger:logger.flask_trace(event,'processing')
            if not event['equipment_valid'] or event['steam_id']!=int(r.account.split(':')[-1]):
                self.reason='native_flask_event_equipment_unavailable'
            elif historical or packet['read_ms']-event['returned_ms']>=2500:
                self.reason='native_flask_historical_event_skipped'
            else:
                layout=project(r,event['items'],event['equipment'],event['creation_epoch'],allow_partial=getattr(r.rules,'EQUIPMENT_PRESENCE_VERSION',0)==1)
                token='flask:native:'+str(scope[0])+':'+str(scope[2])+':'+str(event['call_id'])
                equipment={k:v for k,v in layout.items()if k in ('equipment_slots','held_slots','equipment_presence')}
                if 'equipment_slots' not in equipment:
                    equipment.pop('held_slots',None)
                binding_epoch=binding['binding_epoch']
                player=r.rules.state['players'].get(r.backend.scope[1],{})
                if not equipment_matches(player,layout,scope[2],binding_epoch):
                    r._event({'type':'resource.changed','time_ms':stamp,'event_token':token+':equipment:'+str(binding_epoch),'actor_epoch':scope[2],
                        'payload':{'resources':{},'binding_epoch':binding_epoch,**equipment}})
                if 'equipment_slots' not in layout:event_hands(r,layout['held_slots'],token,stamp,scope[2])
                observations=event['observation'];resources={}
                if observations['fp_status']:resources['fp']={'current':observations['fp']}
                r.backend.active_flask_event=dict(event,run_ms=stamp)
                try:
                    r._event({'type':'flask.used','time_ms':stamp,'event_token':token,'actor_epoch':scope[2],
                        'payload':{'healing_flask':True,'fp_cost_basis':'current_percent','resources':resources,'ailments':observations['ailments']}})
                    self.reason=None
                finally:r.backend.active_flask_event=None
            if logger:logger.flask_trace(event,'finished',reason=self.reason)
            r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(prefix+'credited',str(sequence)))
            processed+=1
            if limit is not None and processed>=limit:break
        return processed
