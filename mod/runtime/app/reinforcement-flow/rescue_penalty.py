"""Shared team rescue penalty state; requires one authoritative game-event adapter.
No game memory reads/writes. Timestamps must share one monotonic clock.
"""
import math
class RescuePenalty:
 def __init__(self,config=None):
  rule=(config or {}).get('darknightSpecialCosts',{}).get('rescueHpPenalty',{})
  self.max_stacks=rule.get('maxStacks',9);self.duration=rule.get('durationSecondsPerStack',30);self.reduction=rule.get('perStackMaxHpReduction',.1)
  self.expiries=[];self.seen=set();self.last_time=None
 def advance(self,now):
  if isinstance(now,bool) or not isinstance(now,(int,float)) or not math.isfinite(now):raise ValueError('invalid time')
  if self.last_time is not None and now<self.last_time:raise ValueError('clock moved backwards')
  self.last_time=now;self.expiries=sorted(t for t in self.expiries if t>now)
  n=len(self.expiries)
  return dict(stacks=n,hp_multiplier=round(max(0,1-n*self.reduction),12),expires=list(self.expiries),effect_id=9480000+n if n else None,game_applied=False)
 def rescued(self,event_id,holder_id,now,*,has_penalty):
  if not event_id or not holder_id:raise ValueError('verified event and holder identities required')
  if type(has_penalty) is not bool:raise ValueError('unknown eligibility')
  self.advance(now)
  # Shared across all participants: duplicate reports of one rescue add only once.
  if event_id not in self.seen:
   self.seen.add(event_id)
   if has_penalty:
    if len(self.expiries)==self.max_stacks:self.expiries.pop(0)
    self.expiries.append(now+self.duration)
  return self.advance(now)
