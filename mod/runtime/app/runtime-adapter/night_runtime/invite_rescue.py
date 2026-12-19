"""Exchange only local rescue expiries among members of the current invite lobby."""
import hashlib
import json
import struct
import time

from .team_identity import observe


def token(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:24]


def exchange(client, lobby, session, value=''):
    encoded=value.encode('ascii')
    if len(encoded)>=384:raise ValueError('rescue_packet_too_large')
    raw=client.call(60,struct.pack('<2Q384s',lobby,session,encoded))
    if len(raw)!=1192:raise ValueError('rescue_lobby_reader_unavailable')
    lobby,clock,count,*members=struct.unpack_from('<QII3Q',raw)
    if not lobby or not clock or count not in (2,3):raise ValueError('invite_lobby_unavailable')
    rows={}
    for i,account in enumerate(members[:count]):
        if not account or account in rows:raise ValueError('invite_roster_changed')
        try:rows[account]=json.loads(raw[40+384*i:40+384*(i+1)].split(b'\0',1)[0])
        except (ValueError,UnicodeError):rows[account]=None
    return lobby,clock,rows


class InviteRescue:
    def __init__(self):
        self.scope=None
        self.offset=None
        self.next_poll=0
        self.expiries=[]
        self.status='waiting_for_expedition'

    def poll(self,r,run_ms):
        run=r.ingress.run
        if self.scope!=run:
            self.next_poll=0;self.scope=run
            self.offset=None
            self.next_poll=0
            self.expiries=[]
        now=time.monotonic()
        if now<self.next_poll:return self.expiries
        self.next_poll=now+1
        try:self._poll(r,run_ms)
        except (ValueError,RuntimeError,OSError,KeyError,TypeError,AttributeError,IndexError,OverflowError,RecursionError,struct.error) as exc:self.status=str(exc)
        return self.expiries

    def _poll(self,r,run_ms):
        view=observe(r)
        session=view['native_session']
        keys={view['local_key'],*(m['key'] for m in view['members'])}
        if len(keys) not in (2,3):self.expiries=[];raise ValueError('waiting_for_invited_teammates')
        client=r.backend.client
        lobby,clock,rows=exchange(client,0,session)
        account=int(r.account.split(':')[-1])
        if account not in rows or len(rows)!=len(keys):raise ValueError('invite_roster_changed')
        scope=token((lobby,session,sorted(keys)))
        mine=token(self.scope)
        if self.offset is None:self.offset=clock*1000-run_ms
        server_now=run_ms+self.offset
        if abs(server_now-clock*1000)>2000:
            self.offset=clock*1000-run_ms
            server_now=run_ms+self.offset
        seen={}
        for member,row in rows.items():
            if member==account or not isinstance(row,list) or len(row)!=5:continue
            group,key,nonce,targets,ends=row
            if (group!=scope or type(key)!=int or key not in keys or key==view['local_key'] or
                    not isinstance(nonce,str) or len(nonce)!=24 or not isinstance(targets,list) or
                    not isinstance(ends,list) or len(ends)>9 or any(type(e)!=int for e in ends)):continue
            if key in seen:raise ValueError('ambiguous_invite_member')
            seen[key]=(nonce,targets,ends)
        player=r.rules.state['players'][r.ingress.players[r.account]]
        team=r.rules.state['teams'][player['team']]
        local=sorted(round(t*1000)+self.offset for t in team['rescue_expiries'] if t*1000>run_ms)
        outgoing=[scope,view['local_key'],mine,sorted(v[0] for v in seen.values()),local[-9:]]
        check,_,members=exchange(client,lobby,session,json.dumps(outgoing,separators=(',',':')))
        if check!=lobby or set(members)!=set(rows):raise ValueError('invite_lobby_changed')
        # Mutual run nonces prevent an old lobby value from a previous
        # expedition applying again. Receiving the same snapshot is idempotent.
        remote=[end-self.offset for _,targets,ends in seen.values() if mine in targets
                for end in ends if server_now<end<=server_now+32000]
        if len(seen)==len(keys)-1 and all(mine in targets for _,targets,_ in seen.values()):
            self.expiries=sorted(remote)[-9:]
            self.status='connected'
        else:
            self.status='waiting_for_teammate_handshake'
