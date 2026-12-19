"""Owned original native vicinity markers -> the one B backlash state entry."""
import json
from .backend import Stale
from .protocol import canonical
GROUPS=('poison_rot','bleed_frost','sleep_madness')
class BacklashIngress:
    def __init__(self,runtime):self.r=runtime;self.reason=None
    def consume(self,snapshot):
        r=self.r;p=getattr(r.observed_source,'backlash',None);a=snapshot['actor'];scope=(r.info['process_started'],a['key'],a['epoch'],int(r.account.split(':')[-1]))
        reason=None
        if not p or not p.get('enabled'):reason='native_backlash_source_unavailable'
        elif tuple(p[k]for k in ('process_started','actor_key','actor_epoch','steam_id'))!=scope:reason='native_backlash_binding_unavailable'
        elif not 0<=r.backend.client.uptime_ms()-p['read_ms']<2500:reason='native_backlash_observation_expired'
        elif not p['ready']:reason='native_backlash_state_unknown:'+str(p['reason'])
        packet_current=reason is None
        groups={key:None for key in GROUPS}
        if packet_current:
            for key in GROUPS:
                g=p['groups'][key]
                if g['state']==1:groups[key]=0
                elif g['state']==2:groups[key]=dict(generation=g['generation'],expires_at_ms=r.native_run.clock(g['expires_ms']))
                else:reason='native_backlash_group_unknown'
        basis=r.rules.snapshot(*r.backend.scope)
        if(basis.get('actor_epoch'),basis.get('binding_epoch'))!=(a['epoch'],a['binding_epoch']):raise Stale('native_backlash_requires_current_binding_first')
        binding=[*scope,a['binding_epoch']];payload=dict(actor_epoch=a['epoch'],binding_epoch=a['binding_epoch'],groups=groups)
        head_key='native-backlash-head:'+r.ingress.run;row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(head_key,)).fetchone();head=json.loads(row[0])if row else {}
        if head.get('binding')==binding and not head.get('complete',True):
            r._event(head['fact']);head['complete']=True;r.store.db.execute('UPDATE meta SET body=? WHERE key=?',(canonical(head),head_key))
        if head.get('binding')==binding and head.get('payload')==payload and head.get('complete'):
            self.reason=reason;return
        serial=head.get('serial',0)+1
        # Serial is only a durable delivery ID. Source generations in groups
        # come exclusively from the native creation/refresh witness.
        now=snapshot['run_ms']
        if packet_current:now=max(now,r.native_run.clock(p['read_ms']))
        fact=dict(type='backlash.observed',event_token='native-backlash:'+str(serial),actor_epoch=a['epoch'],time_ms=now,payload=payload)
        head=dict(binding=binding,payload=payload,serial=serial,fact=fact,witness=p,complete=False)
        r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(head_key,canonical(head)));r._event(fact)
        head['complete']=True;r.store.db.execute('UPDATE meta SET body=? WHERE key=?',(canonical(head),head_key));self.reason=reason
