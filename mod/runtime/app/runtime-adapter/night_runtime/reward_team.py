"""Ephemeral Ququ support on LiveIdentity's existing authenticated TCP channel.

No second reward/growth ledger. Native scope/map/combat samples are cached by
the game thread; the native consumer independently expires this short lease.
"""
import ctypes,struct
from reward_native import Request,Reply

def sample(runtime):
 loop=getattr(runtime,'reward_loop',None)
 if loop is None or loop.driver is None:return None
 scope=loop.driver.scope
 try:raw=runtime.backend.client.call(55,struct.pack('<QQ',scope,0))
 except (RuntimeError,OSError,ValueError,AttributeError):return None
 if len(raw)!=ctypes.sizeof(Reply):return None
 r=Reply.from_buffer_copy(raw)
 if r.abi!=1 or r.status!=1 or r.ticket!=0 or r.revision!=1 or r.handles[2]or r.handles[1]&~7:return None
 return dict(map=r.handles[0],flags=r.handles[1])

def validate(value):
 return isinstance(value,dict)and set(value)=={'map','flags'}and type(value['map'])is int and 0<=value['map']<2**31 and type(value['flags'])is int and 0<=value['flags']<=7

def confirmed_subset(binding,observations,*,complete=True):
 """Surviving members may keep this expedition's confirmed Ququ identity.

 Growth still requires its original full-team agreement. An identity or local
 run change cannot reuse this proof; no replacement authority is invented.
 """
 if not isinstance(binding,dict)or not observations:return False
 try:
  basis=binding['basis'];known={p['account']:p for p in basis['players']}
  keys={m['key']for m in observations[0]['members']}|{observations[0]['local_key']}
  if len(keys)<2 or not keys<={p['local_key']for p in known.values()}:return False
  actual=set()
  for p in observations:
   saved=known[p['account']]
   if p['native_session']!=basis['native_session']or any(p[k]!=saved[k]for k in ('account','local_key','local_run','process_started','lifecycle_epoch')):return False
   if keys!={m['key']for m in p['members']}|{p['local_key']}:return False
   actual.add(p['local_key'])
  return actual==keys if complete else actual<=keys
 except (KeyError,TypeError):return False

def apply(runtime,local,remotes,ready):
 runtime.reward_team_ready=bool(ready and validate(local)and remotes and all(validate(p)for p in remotes))
 loop=getattr(runtime,'reward_loop',None)
 if loop is None or loop.driver is None:return dict(eligible=False,lease_submitted=False)
 on=runtime.reward_team_ready and bool(local['flags']&4)and any(validate(p)and p['map']==local['map']and p['flags']&3==3 for p in remotes)
 r=Request(abi=1,kind=12,scope=loop.driver.scope,ticket=1,map=local['map']if validate(local)else 0)
 r.goods[:]=[int(on),1000,0]
 try:result=struct.unpack('<I',runtime.backend.client.call(54,bytes(r)))[0]
 except (RuntimeError,OSError,ValueError,AttributeError,struct.error):result=3
 if result!=1:runtime.reward_team_ready=False
 return dict(eligible=runtime.reward_team_ready,lease_submitted=result==1,active_requested=bool(on))
