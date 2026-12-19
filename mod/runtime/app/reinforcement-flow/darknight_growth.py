"""Offline darknight benefit calculation, not a game effect or unbounded native counter."""
import math
from growth_transition import family_rule

def benefit(config,archetype,kills,*,attributes_without_this_effect=None):
 if type(kills) is not int or kills<0:raise ValueError('成长次数必须是非负整数')
 rule=config['darknight'];family=family_rule(config,archetype)
 if isinstance(archetype,str) and 'darknightReferenceCount' not in family:raise ValueError('Event growth needs an explicit darknight reference count')
 cap=family.get('darknightReferenceCount',rule['referenceKills'])
 if type(cap) is not int or cap<=0:raise ValueError('Positive darknight reference count required')
 role=type(archetype) is int and 13<=archetype<=22
 base=family.get('darknightReferenceBenefit')
 if base is None:
  base=rule['characterPointsAt99'] if role else family['twilight'][2]*rule['percentBenefitMultiplier']
 if kills<=cap:
  t=kills/cap;points=config['curve']
  ratio=0
  for (x,y),(xx,yy) in zip(points,points[1:]):
   if x<=t<=xx:ratio=y+(yy-y)*(t-x)/(xx-x);break
  value=base*ratio
  if role and kills:value=max(1,math.floor(value+1e-8))
 else:
  # Difference of logarithms avoids converting an arbitrarily large kill count to float.
  tail=1+rule['tail']['candidateRate']*(math.log2(kills)-math.log2(cap))
  if archetype in (12,24,28,32):
   # Decay remaining damage / non-trigger chance; never cross the numeric boundary.
   value=100*(-math.expm1(math.log1p(-base/100)*tail))
   value=min(value,math.nextafter(100,0))
  else:value=base*tail
  if role:value=math.floor(value+1e-8)
 event=family.get('growthEvent','enemy.defeated')
 result=dict(referenceBenefit=base,referenceCount=cap,benefit=value,unlimitedGrowthCount=True,
             unlimitedKillCount=event=='enemy.defeated',growthEvent=event,game_applied=False)
 if role:
  if attributes_without_this_effect is None:result['finalAttributes']=None
  else:
   if len(attributes_without_this_effect)!=2 or any(type(x) is not int or not 1<=x<=99 for x in attributes_without_this_effect):raise ValueError('需要排除此词条自身加成后的两项真实属性值（1至99），不能重复相加')
   result['finalAttributes']=[min(99,x+value) for x in attributes_without_this_effect]
 return result
