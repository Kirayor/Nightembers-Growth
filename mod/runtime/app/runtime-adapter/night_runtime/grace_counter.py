"""Native team-opened statistic -> run-scoped penalty, without invented grace IDs."""
import json

from .backend import Unavailable
from .grace_observation import sample
from .protocol import canonical


def consume(runtime, snapshot):
    r=runtime
    if 'grace.counter' not in r.ingress.verified_hooks:return
    run,player=r.backend.scope
    actor=snapshot['actor']
    try:
        observation=sample(r,dict(status='connected',run=run,player=player,
            actor_epoch=actor['epoch'],binding_epoch=actor['binding_epoch']))
    except Unavailable:
        return
    count=observation['team_opened']
    if type(count) is not int or count<0:return
    # The native statistic is already a team total. Retain its greatest known
    # value within this confirmed run; missing reads are never a zero update.
    head_key='native-grace-head:'+run
    row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(head_key,)).fetchone()
    if row and count<=int(row[0]):return
    key='native-grace-event:'+run+':'+str(count)
    row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
    if row:fact=json.loads(row[0])
    else:
        clock=r.store.db.execute('SELECT body FROM meta WHERE key=?',('run-clock:'+run,)).fetchone()
        fact=dict(type='grace.counter',event_token='native-grace:'+str(count),
            time_ms=max(snapshot['run_ms'],int(clock[0]) if clock else 0),
            payload=dict(team_opened=count))
        # Retain the exact fact across a pending shared-authority delivery.
        r.store.db.execute('INSERT INTO meta VALUES(?,?)',(key,canonical(fact)))
    r._event(fact)
    r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(head_key,str(count)))
