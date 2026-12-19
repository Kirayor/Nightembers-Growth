"""Candidate negative selection policy. No claim that a selection has a game row."""
from dataclasses import dataclass
import copy
import json
import hashlib
from pathlib import Path
import secrets
from itertools import combinations

ATTRIBUTES=('addLifeForceStatus','addWillpowerStatus','addEndureStatus','addStrengthStatus','addDexterityStatus','addMagicStatus','addFaithStatus','addLuckStatus')

@dataclass(frozen=True)
class Negative:
 key:str
 name:str
 fields:tuple
 capability:str=''
 native:bool=False

POOL=(
 Negative('hp','生命上限降低',('maxHpRate',)),
 Negative('fp','专注上限降低',('maxMpRate',)),
 Negative('stamina','精力上限降低',('maxStaminaRate',)),
 Negative('physical_taken','受到的物理伤害增加',('neutralDamageCutRate','slashDamageCutRate','blowDamageCutRate','thrustDamageCutRate')),
 Negative('element_taken','属性承伤增加',('magicDamageCutRate','fireDamageCutRate','thunderDamageCutRate','darkDamageCutRate')),
 Negative('element_attack','属性攻击降低',('magicAttackRate','fireAttackRate','thunderAttackRate','darkAttackRate'),'element'),
 Negative('fp_cost','专注值消耗增加',('artsConsumptionRate','magicConsumptionRate','miracleConsumptionRate'),'fp'),
 Negative('runes','获得卢恩减少',('soulRate',)),
 Negative('resistance','异常抵抗降低',('changePoisonResistPoint','changeDiseaseResistPoint','changeBloodResistPoint','changeCurseResistPoint','changeFreezeResistPoint','changeSleepResistPoint','changeMadnessResistPoint')),
)
BY_KEY={n.key:n for n in POOL}
LEGACY_REMOVED_KEYS=frozenset(('element_attack','fp_cost'))

def native_candidates(catalog):
 """Project C's full evidence catalog to stable category identities, not tiers."""
 if not isinstance(catalog,dict) or catalog.get('schema')!=1 or not isinstance(catalog.get('categories'),list):
  raise ValueError('Native ordinary catalog schema unavailable')
 result=[];seen=set();names=set()
 for category in catalog['categories']:
  key=category.get('key')
  if category.get('kind')!='native_attachment_with_original_chain':continue
  fields=category.get('conflicting_attribute_fields',[])
  if (not isinstance(key,str) or not key.startswith('native.') or key in seen or
      not isinstance(category.get('name'),str) or not category['name'] or
      category['name'] in names or category.get('selection_weight')!='one_per_named_category' or
      not isinstance(fields,list) or len(fields)!=len(set(fields)) or any(f not in ATTRIBUTES for f in fields) or
      not isinstance(category.get('original_variants'),list) or not category['original_variants']):
   raise ValueError('Invalid native ordinary category')
  if any(not isinstance(v,dict) or type(v.get('attachment_id')) is not int or
         v['attachment_id']<=0 or v.get('source_attachment',{}).get('isDebuff')!=1 for v in category['original_variants']):
   raise ValueError('Native ordinary category lacks original debuff evidence')
  mapping=category.get('quality_mapping');variant_ids={v['attachment_id'] for v in category['original_variants']}
  if (not isinstance(mapping,dict) or any(type(mapping.get(q)) is not int or mapping[q] not in variant_ids for q in ('blue','purple')) or
      not isinstance(category.get('quality_mapping_provenance'),str) or 'project' not in category['quality_mapping_provenance'].lower()):
   raise ValueError('Native ordinary project quality mapping unavailable')
  if category.get('native_fixed_attribute_pair') is True:
   if len(fields)!=2:raise ValueError('Native fixed pair fields unavailable')
   variants={v['attachment_id']:v for v in category['original_variants']}
   for q in ('blue','purple'):
    changes=variants[mapping[q]].get('original_attribute_changes',{})
    flattened={field:value for row in changes.values() for field,value in row.items()}
    if set(flattened)!=set(fields) or any(value!=-3 for value in flattened.values()):
     raise ValueError('Native fixed pair original values unavailable')
  seen.add(key);names.add(category['name']);result.append(dict(key=key,name=category['name'],conflict_fields=list(fields)))
 return result

def prepare_native_config(config,root):
 """Freeze the selectable C identities into B settings when native keys are active."""
 policy=config.get('ordinaryNegativePolicy',{});active=policy.get('activeGeneralKeys',[])
 if not isinstance(active,list) or any(not isinstance(key,str) or not key for key in active) or len(active)!=len(set(active)):
  raise ValueError('Invalid ordinary negative active keys')
 inactive=policy.get('inactiveUnconfirmedKeys',[])
 if not isinstance(inactive,list) or any(not isinstance(key,str) for key in inactive) or set(active)&set(inactive):
  raise ValueError('Ordinary negative active/inactive conflict')
 if any(key not in BY_KEY and not key.startswith('native.') for key in active):
  raise ValueError('Configured ordinary negative category unavailable')
 requested=[key for key in active if isinstance(key,str) and key.startswith('native.')]
 if not requested:return
 expansion=policy.get('nativeExpansion',{});path=expansion.get('catalog')
 if not isinstance(path,str) or not path:raise ValueError('Native ordinary catalog path unavailable')
 catalog_path=Path(root)/path
 # Packaged C resources live next to the content modules; this explicit
 # fallback is only for the standard workspace path, never an arbitrary path.
 if not catalog_path.is_file() and path=='content-delivery/scratch/native-ordinary-20261108/native-ordinary-catalog.json':
  catalog_path=Path(root)/'content-delivery/native-ordinary-catalog.json'
 try:catalog=json.loads(catalog_path.read_text(encoding='utf-8-sig'))
 except (OSError,ValueError) as exc:raise ValueError('Native ordinary catalog unavailable') from exc
 candidates=native_candidates(catalog);by_key={v['key']:v for v in candidates}
 if len(requested)!=len(set(requested)) or any(key not in by_key for key in requested):
  raise ValueError('Configured native ordinary category unavailable')
 # Persist the entire identity projection so changing any selectable catalog
 # semantics cannot silently alter draws for a resumed database.
 expansion['resolvedCandidates']=[by_key[key] for key in requested]
 # Guard the shared C mapping and chain references across restarts; no
 # original tier is inferred from attachment numbering or weights here.
 encoded=json.dumps(catalog,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')
 expansion['catalogFingerprint']=hashlib.sha256(encoded).hexdigest()

def eligible(effect,capabilities,config=None):
 """Capabilities must come from the actual weapon; None means unresolved, not unrestricted."""
 if capabilities is None:raise ValueError('必须先解析实际武器能力，不能将未知武器当作全适配')
 capabilities=set(capabilities)
 if capabilities & {'magic','fire','lightning','holy'}:capabilities.add('element')
 if capabilities & {'skill_fp','sorcery','incantation'}:capabilities.add('fp')
 positive=set(effect['fields'])
 role=type(effect['archetype']) is int and 13<=effect['archetype']<=22
 if role:
  remaining=[key for key in ATTRIBUTES if key not in positive]
  return [Negative('attribute_pair:'+','.join(pair),'双属性降低：'+','.join(pair),pair) for pair in combinations(remaining,2)]
 extras=[]
 if config is not None:
  policy=config.get('ordinaryNegativePolicy',{});active=policy.get('activeGeneralKeys',[])
  requested=[key for key in active if isinstance(key,str) and key.startswith('native.')]
  values=policy.get('nativeExpansion',{}).get('resolvedCandidates',[])
  if requested and not values:
   config=copy.deepcopy(config);prepare_native_config(config,Path(__file__).resolve().parent.parent)
   values=config['ordinaryNegativePolicy']['nativeExpansion']['resolvedCandidates']
  if requested and ({v['key'] for v in values}!=set(requested) or len(values)!=len(requested)):
   raise ValueError('Native ordinary catalog not prepared')
  extras=[Negative(v['key'],v['name'],tuple(v['conflict_fields']),native=True) for v in values]
 return [n for n in POOL+tuple(extras) if (not role or n.key.startswith('attribute:'))
         and not positive.intersection(n.fields)
         and (not n.capability or n.capability in capabilities)]

def materialize(negative,quality,config):
 if quality not in (1,2):raise ValueError('普通黄昏只支持蓝／紫档')
 fields={} if negative.native else {field:config['negativeBluePurple'][field][quality-1] for field in negative.fields}
 result=dict(key=negative.key,name=negative.name,quality=quality,fields=fields,game_applied=False)
 if negative.native:result['native_source']=dict(key=negative.key,mode='native_attachment_with_original_chain')
 return result

def select(effect,quality,capabilities,config,*,existing_key=None,randbelow=secrets.randbelow):
 candidates=eligible(effect,capabilities,config)
 policy=config.get('ordinaryNegativePolicy',{})
 active=set(policy.get('activeGeneralKeys',BY_KEY))
 if active & set(policy.get('inactiveUnconfirmedKeys',[])):
  raise ValueError('Ordinary negative active/inactive conflict')
 # Deprecated candidates can still be resolved from a saved item, but never
 # re-enter the pool used to draw a new ordinary negative.
 candidates=[n for n in candidates if n.key.startswith('attribute_pair:') or n.key in active or
             existing_key is not None and n.key==existing_key and
             n.key in LEGACY_REMOVED_KEYS]
 if existing_key is not None:
  selected=next((n for n in candidates if n.key==existing_key),None)
  if selected is None:raise ValueError('原负面不再适配；需处理武器变化，不能悄悄重抽')
 else:
  candidates=[n for n in candidates if n.key!='native.8520000']
  if not candidates:raise ValueError('没有适配负面')
  # Equal probability per named effect, not per parameter field.
  selected=candidates[randbelow(len(candidates))]
 return materialize(selected,quality,config)

def select_special(config,*,randbelow=secrets.randbelow):
 """Select the category first, then its parameters."""
 keys=config['specialNegativePool']['keys']
 if not keys or len(keys)!=len(set(keys)):raise ValueError('Invalid special category pool')
 supported={'flask_fp','flask_pair','rune_burden','grace_burden','rune_proc','critical',
            'combo_fatigue','poison_rot','bleed_frost','sleep_madness','team_rescue','full_hp_attack','partial_fp_attack'}
 if set(keys)-supported:raise ValueError('Configured special category is not implemented; do not renormalize')
 result={'key':keys[randbelow(len(keys))]}
 if result['key']=='flask_pair':
  rule=config['darknightSpecialCosts']['flaskAilments'];pool=list(rule['pool'])
  if rule['drawCount']!=2 or len(pool)!=len(set(pool)):raise ValueError('Invalid fixed flask pair pool')
  result['pair']=[pool.pop(randbelow(len(pool))),pool.pop(randbelow(len(pool)))]
 return result

def resolve_catalog_branch(catalog,effect,selection):
 """Refuse a nonexistent native combination instead of replacing a negative silently."""
 matches=[e for e in catalog['effects'] if e['archetype']==effect['archetype']
          and e['quality']==selection['quality'] and e['negative']
          and e['negativeFields']==selection['fields']]
 if len(matches)!=1:raise ValueError('此随机组合尚未生成唯一的游戏参数，不能执行写入')
 return matches[0]
