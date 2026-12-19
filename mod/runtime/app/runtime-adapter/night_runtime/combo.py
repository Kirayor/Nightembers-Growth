"""Current native own-chain stage -> existing B combo.changed after binding facts."""
from .backend import Stale
from .protocol import canonical
import json

class ComboIngress:
    def __init__(self,runtime):self.r=runtime;self.reason=None

    def consume(self,snapshot):
        r=self.r;p=getattr(r.observed_source,'combo',None)
        actor=snapshot['actor'];scope=(r.info['process_started'],actor['key'],actor['epoch'],int(r.account.split(':')[-1]))
        reason=None
        if not p or not p.get('enabled'):reason='native_combo_source_unavailable'
        elif tuple(p[k]for k in ('process_started','actor_key','actor_epoch','steam_id'))!=scope:reason='native_combo_binding_unavailable'
        elif not 0<=r.backend.client.uptime_ms()-p['read_ms']<2500:reason='native_combo_observation_expired'
        elif not p['ready']:reason='native_combo_stage_unknown:'+str(p['reason'])
        stage=None if reason else p['stage'];binding=[scope[0],scope[1],scope[2],actor['binding_epoch']]
        head_key='native-combo-head:'+r.ingress.run;row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(head_key,)).fetchone()
        head=json.loads(row[0])if row else {};gap=head.get('gap',0)
        if stage is None and(head.get('binding')!=binding or head.get('known')is not False):gap+=1
        token=('combo:unavailable:'+':'.join(map(str,binding))if stage is None else
            'combo:native:'+':'.join(map(str,(scope[0],p['source_epoch'],scope[2],p['revision']))))+':gap:'+str(gap)
        key='native-combo-event:'+r.ingress.run+':'+token
        row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
        if row and json.loads(row[0]).get('complete'):
            self.reason=reason;return
        basis=r.rules.snapshot(*r.backend.scope)
        if(basis.get('actor_epoch'),basis.get('binding_epoch'))!=(actor['epoch'],actor['binding_epoch']):raise Stale('native_combo_requires_current_binding_first')
        event_time=snapshot['run_ms']if stage is None else max(snapshot['run_ms'],r.native_run.clock(p['read_ms']))
        fact=json.loads(row[0])['fact']if row else {'type':'combo.changed','event_token':token,'actor_epoch':actor['epoch'],'time_ms':event_time,
            'payload':{'stage':stage}}
        if not row:r.store.db.execute('INSERT INTO meta VALUES(?,?)',(key,canonical(dict(fact=fact,witness=p,complete=False))))
        r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(head_key,canonical(dict(binding=binding,known=stage is not None,gap=gap))))
        r._event(fact)
        r.store.db.execute('UPDATE meta SET body=? WHERE key=?',(canonical(dict(fact=fact,witness=p,complete=True)),key))
        self.reason=reason
