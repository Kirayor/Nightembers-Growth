"""Persistent upgrade decisions. No game writes; an instance-identity adapter is required."""
import json,sqlite3,secrets
from copy import deepcopy

def weighted_choice(weights, randbelow=secrets.randbelow):
 """One slot per named branch; callers must not remove unavailable code paths."""
 if not weights or any(type(v) is not int or v < 0 for v in weights.values()):
  raise ValueError('Nonnegative integer branch weights required')
 total=sum(weights.values())
 if not total:raise ValueError('Empty distribution')
 roll=randbelow(total)
 if type(roll) is not int or not 0<=roll<total:raise ValueError('Invalid random result')
 for key,value in weights.items():
  if roll<value:return key
  roll-=value

def draw_kind(config, quality, *, existing=None, randbelow=secrets.randbelow):
 """Shared by formal generation and upgrades. Gold preserves an existing form."""
 if quality not in (0,1,2,3):raise ValueError('Unknown weapon quality')
 if existing is None:
  weights=config['formalDistribution']['directQualityWeights'][('white','blue','purple','gold')[quality]]
 elif quality==3 or existing=='darknight':
  return existing
 else:
  key='twilight_to_purple' if existing=='twilight' else ('blessing_to_blue' if quality==1 else 'blessing_to_purple')
  weights=config['reinforcement'][key]
 if sum(weights.values())!=100:raise ValueError('Branch weights must sum to 100')
 # Stable thresholds retain the existing 0..39 twilight / 0..19 darknight convention.
 ordered={k:weights[k] for k in ('darknight','twilight','blessing') if k in weights}
 return weighted_choice(ordered,randbelow)

def active_catalog(catalog):
 if "sharedNegatives" not in catalog:return catalog
 selected=set()
 for offer in catalog["offers"]:
  selected.update(offer.get("randomEffects",offer["effects"]))
 result=deepcopy(catalog)
 result["effects"]=[e for i,e in enumerate(result["effects"]) if i in selected and "rows" in e and "priority" in e]
 return result

class UpgradeLedger:
 """Legacy native-catalog preview only; use GameplayCore for all event reduction.

 The old call has no player/team/capability identity and cannot execute gameplay.
 Its darknight failure describes missing catalog resources, not missing core rules.
 """
 def __init__(self,path,catalog,dusk_probability,darknight_probability=0):
  if dusk_probability is None or not 0<=dusk_probability<=100:raise ValueError('An explicitly chosen probability is required')
  if not 0<=darknight_probability<=100:raise ValueError('Invalid darknight probability')
  self.darknight_probability=darknight_probability
  self.db=sqlite3.connect(path);self.db.execute('CREATE TABLE IF NOT EXISTS decisions (run TEXT,item TEXT,quality INTEGER,request TEXT,result TEXT,confirmed INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(run,item,quality))');self.catalog=active_catalog(catalog);self.probability=dusk_probability
 @classmethod
 def from_rules(cls,path,catalog,rules):
  for key in ('blessing_to_blue','blessing_to_purple','twilight_to_purple'):
   if sum(rules[key].values())!=100 or any(not 0<=v<=100 for v in rules[key].values()):raise ValueError('Branch probabilities must sum to 100')
  if rules['blessing_to_blue']!=rules['blessing_to_purple']:raise ValueError('Different blessing probabilities require a quality-aware policy')
  return cls(path,catalog,rules['blessing_to_blue']['twilight'],rules['twilight_to_purple']['darknight'])
 def close(self):self.db.close()
 def prepare_transition(self,run,item,target_quality,source_attach,confirmed_kills):
  from growth_transition import plan_transition
  row=self.db.execute('SELECT request,result FROM decisions WHERE run=? AND item=? AND quality=?',(run,item,target_quality)).fetchone()
  if not row:raise ValueError('必须先保存本次强化的抽取结果')
  request,result=map(json.loads,row)
  source=next(e for e in self.catalog['effects'] if e['attach']==source_attach)
  if source['archetype']!=request['archetype'] or source['quality']!=request['quality'] or bool(source['negative'])!=request['dusk'] or sorted(source['negativeFields'])!=request['negative_keys']:
   raise ValueError('当前源武器词条与抽取时不一致，不能套用旧决策')
  return plan_transition(self.catalog,source_attach,result,confirmed_kills=confirmed_kills)
 def plan(self,run,item,archetype,quality,dusk,growth,negative_keys=(),randbelow=secrets.randbelow):
  if not run or not item:raise ValueError('Verified run and durable instance identities required')
  if type(quality) is not int or quality not in (0,1) or type(growth) is not int or growth<0 or (quality==0 and dusk):raise ValueError('Unsupported source state')
  if dusk and not negative_keys:raise ValueError('Existing twilight penalty must be identified')
  if dusk and self.darknight_probability:
   raise ValueError('Legacy catalog lacks darknight resource mapping; use GameplayCore; no renormalization or reroll')
  target=quality+1
  request=dict(archetype=archetype,quality=quality,dusk=bool(dusk),negative_keys=sorted(negative_keys))
  request_json=json.dumps(request,sort_keys=True)
  self.db.execute('BEGIN IMMEDIATE')
  try:
   found=self.db.execute('SELECT request,result FROM decisions WHERE run=? AND item=? AND quality=?',(run,item,target)).fetchone()
   if found:
    if found[0]!=request_json:raise ValueError('Conflicting identity or source state; do not reroll')
    result=json.loads(found[1])
    current=next((e for e in self.catalog['effects'] if e['attach']==result['attach']),None)
    if current is None or current['negativeFields']!=result['negative_fields']:raise ValueError('Saved outcome is unavailable in the current catalog; do not reroll')
    self.db.commit();return result
   previous=self.db.execute('SELECT result,confirmed FROM decisions WHERE run=? AND item=? AND quality=?',(run,item,quality)).fetchone()
   prior_floor={}
   if previous:
    prior=json.loads(previous[0])
    if not previous[1] or prior['dusk']!=bool(dusk) or prior['archetype']!=archetype or sorted(prior['negative_fields'])!=sorted(negative_keys):raise ValueError('Previous step is unconfirmed or source differs')
    if 'benefit_floor' not in prior:raise ValueError('Previous decision lacks retained benefit data')
    if growth<prior['growth_at_upgrade']:raise ValueError('Growth reset requires a new lifecycle identity')
    prior_floor=prior['benefit_floor']
   from growth_transition import benefit_floor
   sources=[e for e in self.catalog['effects'] if e['archetype']==archetype and e['quality']==quality and bool(e['negative'])==bool(dusk) and sorted(e['negativeFields'])==sorted(negative_keys)]
   if len(sources)!=1:raise ValueError('Unique source effect required')
   floor=benefit_floor(sources[0],growth,prior_floor)
   preview_config={'reinforcement':{'blessing_to_blue':{'blessing':100-self.probability,'twilight':self.probability},'blessing_to_purple':{'blessing':100-self.probability,'twilight':self.probability}}}
   target_dusk=bool(dusk) or draw_kind(preview_config,target,existing='blessing',randbelow=randbelow)=='twilight'
   candidates=[e for e in self.catalog['effects'] if e['archetype']==archetype and e['quality']==target and bool(e['negative'])==target_dusk]
   if dusk:candidates=[e for e in candidates if sorted(e['negativeFields'])==sorted(negative_keys)]
   if not candidates:raise ValueError('No candidate preserves the requested penalty')
   chosen=candidates[randbelow(len(candidates))] if len(candidates)>1 else candidates[0]
   result=dict(archetype=archetype,quality=target,dusk=target_dusk,growth_at_upgrade=growth,attach=chosen['attach'],negative_fields=chosen['negativeFields'],growth_channel=chosen['priority'],output_base=chosen['base'],cap=chosen['capKills'],name=chosen['name'],game_applied=False)
   result.update(benefit_floor=floor,source_benefit_floor=prior_floor,growth_policy='retain-benefit-until-curve-catches-up',mode='legacy-catalog-preview',executable=False)
   self.db.execute('INSERT INTO decisions(run,item,quality,request,result) VALUES(?,?,?,?,?)',(run,item,target,request_json,json.dumps(result,ensure_ascii=False)));self.db.commit();return result
  except Exception:self.db.rollback();raise
 def confirm(self,run,item,quality,observed_attach):
  row=self.db.execute('SELECT result FROM decisions WHERE run=? AND item=? AND quality=?',(run,item,quality)).fetchone()
  if not row or json.loads(row[0])['attach']!=observed_attach:raise ValueError('Observed game result does not match plan')
  self.db.execute('UPDATE decisions SET confirmed=1 WHERE run=? AND item=? AND quality=?',(run,item,quality));self.db.commit()
