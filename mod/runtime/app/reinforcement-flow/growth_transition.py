"""Offline effect transition plans. These are not memory addresses or write commands."""
from copy import deepcopy

def family_rule(config,archetype):
 """One config lookup for kill families and explicitly configured event families."""
 if type(archetype) is int and 0<=archetype<len(config['archetypes']):
  return config['archetypes'][archetype]
 if isinstance(archetype,str) and archetype in config.get('eventGrowthFamilies',{}):
  return config['eventGrowthFamilies'][archetype]
 raise ValueError('Unknown configured growth family')

def family_caps(config,archetype):
 family=family_rule(config,archetype)
 if isinstance(archetype,str) and 'growthCaps' not in family:raise ValueError('Event growth caps must be configured explicitly')
 caps=family.get('growthCaps',config['growthCaps'])
 if (not isinstance(caps,list) or len(caps)!=3 or any(type(n) is not int or n<=0 for n in caps)
     or caps!=sorted(set(caps))):raise ValueError('Three increasing positive growth caps required')
 return caps

def output_at(effect,kills):
 if type(kills) is not int or kills<0:raise ValueError('有效击杀数必须是非负整数')
 if kills==0:return dict(id=None,fields={})
 # Catalog rows already contain the approved curve, integer rounding and penalties.
 index=min(kills,effect['capKills'])-1
 return deepcopy(effect['rows'][index])

def retained_output(effect,kills,floor):
 raw=output_at(effect,kills);result=deepcopy(raw)
 if not kills:return result
 for key,value in floor.items():
  if key not in effect['fields'] or key in effect['negativeFields']:
   raise ValueError('保底只能用于正面收益字段')
  current=result['fields'][key]
  result['fields'][key]=(min if effect['fields'][key]<1 else max)(current,value)
 if result['fields']!=raw['fields']:result['id']=None
 return result

def benefit_floor(effect,kills,previous=None):
 current=retained_output(effect,kills,previous or {})
 return {k:current['fields'][k] for k in effect['fields'] if k in current['fields'] and k not in effect['negativeFields']}

def plan_transition(catalog,source_attach,decision,*,confirmed_kills):
 effects={e['attach']:e for e in catalog['effects']}
 source=effects[source_attach];target=effects[decision['attach']]
 if source['archetype']!=target['archetype'] or target['quality']!=source['quality']+1:
  raise ValueError('强化必须保持词条类型并只提升一个品质')
 if decision['archetype']!=target['archetype'] or decision['quality']!=target['quality'] or bool(decision['dusk'])!=bool(target['negative']):
  raise ValueError('抽取记录与目标词条不一致')
 if decision['negative_fields']!=target['negativeFields']:
  raise ValueError('目标负面与已保存抽取结果不一致')
 if source['negative'] and (not target['negative'] or set(source['negativeFields'])!=set(target['negativeFields'])):
  raise ValueError('黄昏不能退回祝福或更换原负面种类')
 if confirmed_kills<decision['growth_at_upgrade']:
  raise ValueError('计数小于抽取时记录；需先确认死亡或新一局状态')
 if 'benefit_floor' not in decision:raise ValueError('旧决策缺少强化保底值，需要重新确认源收益，不能静默重算')
 before=retained_output(source,confirmed_kills,decision.get('source_benefit_floor',{}))
 raw_after=output_at(target,confirmed_kills)
 after=retained_output(target,confirmed_kills,decision['benefit_floor'])
 override=after['fields']!=raw_after['fields']
 # A synthesized output is not the native row identified by raw_after.id.
 if override:after['id']=None
 def penalty(effect):
  listener=effect.get('negativeListener',-1)
  if listener==-1:return None
  entry=next((n for n in catalog.get('sharedNegatives',[]) if n['listener']==listener),None)
  if entry is None or entry['fields']!=effect['negativeFields']:raise ValueError('独立负面输出缺失或字段不一致')
  return deepcopy(entry)
 source_penalty=penalty(source);target_penalty=penalty(target)
 return dict(source_penalty=source_penalty,target_penalty=target_penalty,
  penalty_active=target_penalty is not None or bool(target['negativeFields']),
  source_attach=source_attach,target_attach=target['attach'],
  preserved_kills=confirmed_kills,before=before,after=after,native_after=raw_after,
  requires_benefit_override=override,benefit_floor=deepcopy(decision['benefit_floor']),
  old_effect_ids=[r['id'] for r in source['rows']]+[source['listener'],source['pulse']],
  target_listener=target['listener'],source_channel=source['priority'],target_channel=target['priority'],
  requires_verified_item_identity=True,requires_exclusive_effect_ownership=True,
  executable=False,game_applied=False,
  limitation='共享效果可能属于其他武器；未确认独立归属前，不能按此清理角色效果。累计击杀数必须来自实测计数，不能用封顶后的输出档位代替。')
