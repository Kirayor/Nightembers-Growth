"""Capability filtering. Preference weights are paused in the frozen delivery."""
ACTION={8:'guard_counter',9:'critical',10:'charged',11:'jump',25:'dual_wield',26:'two_hand',27:'first_light',29:'sprint',30:'roll'}

def weight(archetype,profile):
 action=ACTION.get(archetype)
 if action is None:return dict(weight=100,reason='此模块未调整该词条')
 evidence=profile.get('actions',{}).get(action)
 if evidence is None:return dict(weight=100,reason='未提供不支持证据；保持等权')
 if evidence.get('supported') is False:return dict(weight=0,reason='不支持对应动作')
 return dict(weight=100,reason='偏好权重暂停；支持动作等权')

def distribution(archetypes,profile):
 rows=[dict(archetype=a,**weight(a,profile)) for a in archetypes]
 total=sum(r['weight'] for r in rows)
 for r in rows:r['probability']=r['weight']/total if total else 0
 return rows
