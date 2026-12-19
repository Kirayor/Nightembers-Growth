"""Resolve a verified generation observation for B without drawing randomness.

The graph is evidence for lower-level references only; callers must supply an
independently verified upper-level source and stable item identity from A.
"""
import json
from copy import deepcopy
from pathlib import Path

CATALOG_DIR=Path(__file__).resolve().parent/'runtime-catalog'
SOURCES={'enemy','ground','chest','merchant','boss-reward','starter'}
ACTIONS=('spell','sorcery','skill_fp','guard_counter','critical','charged','jump','incantation',
         'dual_wield','two_hand','first_light','sprint','roll')
ATTACK_FIELDS=('attackBasePhysics','attackBaseMagic','attackBaseFire','attackBaseThunder','attackBaseDark')
CAST_FIELDS=('enableMagic','enableSorcery','enableMiracle')

def resolve_loaded_capabilities(weapon_fields):
    """Interpret an already-observed loaded weapon row, without inferring its source.

    Unknown actions and capabilities remain explicit; the caller is responsible
    for verifying that the row belongs to the actual item being processed.
    """
    if not isinstance(weapon_fields,dict):raise ValueError('loaded_weapon_fields_required')
    for key in ATTACK_FIELDS:
        if key in weapon_fields and (type(weapon_fields[key]) is not int or not 0<=weapon_fields[key]<=65535):
            raise ValueError('invalid_loaded_weapon_field:'+key)
    for key in CAST_FIELDS:
        if key in weapon_fields and (type(weapon_fields[key]) is not int or weapon_fields[key] not in (0,1)):
            raise ValueError('invalid_loaded_weapon_field:'+key)
    for key in ('wepType','swordArtsParamId'):
        if key in weapon_fields and type(weapon_fields[key]) is not int:
            raise ValueError('invalid_loaded_weapon_field:'+key)
    missing=['loaded_weapon_field.'+key for key in ATTACK_FIELDS+CAST_FIELDS+('wepType','swordArtsParamId') if key not in weapon_fields]
    capabilities=set()
    if weapon_fields.get('attackBasePhysics',0)>0:capabilities.add('physical')
    if any(weapon_fields.get(key,0)>0 for key in ATTACK_FIELDS[1:]):capabilities.add('element')
    # NR: enableMagic is 魔法; enableSorcery is 呪術, not the staff flag.
    sorcery=bool(weapon_fields['enableMagic']) if 'enableMagic' in weapon_fields else None
    miracle=bool(weapon_fields['enableMiracle']) if 'enableMiracle' in weapon_fields else None
    if sorcery:capabilities.add('sorcery')
    if miracle:capabilities.add('incantation')
    if sorcery or miracle:capabilities.add('fp')
    actions={name:{'supported':None,'reason':'action behavior not verified'} for name in ACTIONS}
    actions['sorcery']={'supported':sorcery,'reason':'EquipParamWeapon.enableMagic' if sorcery is not None else 'enableMagic parameter unavailable'}
    actions['incantation']={'supported':miracle,'reason':'EquipParamWeapon.enableMiracle' if miracle is not None else 'enableMiracle parameter unavailable'}
    if sorcery is False and miracle is False and weapon_fields.get('enableSorcery')==0:
        actions['spell']={'supported':False,'reason':'weapon has no casting flags'}
    for key in ('element','fp'):
        if key not in capabilities:missing.append('verified_'+key+'_capability')
    return {'capabilities':sorted(capabilities),'actions':actions,'unknown':missing,
            'weapon_skill_id':weapon_fields.get('swordArtsParamId')}

class WeaponSourceResolver:
    def __init__(self,profile,catalog_dir=None):
        if profile not in ('vanilla','arms-anew-moreweapons'):raise ValueError('unknown profile')
        directory=Path(catalog_dir) if catalog_dir is not None else CATALOG_DIR
        with (directory/(profile+'.json')).open('rt',encoding='utf8') as stream:
            catalog=json.load(stream)
        if catalog.get('schema')!=1 or catalog.get('revision')!='2026-10-28-delivery-v1' or catalog.get('profile')!=profile:
            raise ValueError('source catalog schema, revision or profile mismatch')
        self.profile=profile
        self.weapons={int(key):value for key,value in catalog['weapons'].items()}
        self.custom={int(key):value for key,value in catalog['custom'].items()}
        self.graph={'profile':profile,'note':catalog['note'],'lotReferences':catalog['lotReferences']}
        pool_entries=catalog.get('poolEntries')
        if pool_entries is not None and not isinstance(pool_entries,list):raise ValueError('invalid poolEntries')
        self.graph['poolEntries']=pool_entries

    def lot_references(self,table,lot_id):
        return {'entries':[r for r in self.graph['lotReferences'] if r['table']==table and r['lotId']==lot_id],
                'source':None,'reason':'lot reference does not identify ground, chest, boss or other upper-level source',
                'evidence':self.graph['note']}

    def pool_references(self,pool_id):
        """Return identified pool rows only; absence does not prove an empty pool."""
        if type(pool_id) is not int:raise ValueError('pool ID must be an integer')
        rows=self.graph['poolEntries']
        if rows is None:
            return {'status':'unavailable','entries':None,'source':None,
                    'reason':'pool entries unavailable in this catalog','evidence':self.graph['note']}
        entries=deepcopy([r for r in rows if r['pool']==pool_id])
        return {'status':'identified' if entries else 'no_identified_entries','entries':entries,'source':None,
                'reason':'identified references only; omitted or unresolved rows and upper-level source are unknown',
                'evidence':self.graph['note']}

    def prepare(self,*,item,definition,quality,source=None,source_verified=False,custom_id=None,
                observed_capabilities=None,observed_actions=None,starter=False,observed_weapon_skill_id=None):
        if type(source_verified) is not bool or type(starter) is not bool:
            raise ValueError('source_verified and starter must be explicit booleans')
        if isinstance(quality,str):quality={'white':0,'blue':1,'purple':2,'gold':3}.get(quality)
        missing=[]
        if not isinstance(item,str) or not item:missing.append('stable_item')
        if type(definition) is not int:missing.append('definition')
        if type(quality) is not int or quality not in (0,1,2,3):missing.append('observed_quality')
        if not source_verified or source not in SOURCES:missing.append('verified_upper_level_source')
        custom=None
        if custom_id is not None:
            custom=self.custom.get(custom_id)
            if custom is None:missing.append('custom_weapon_definition')
            elif custom['targetWeaponId']!=definition:missing.append('custom_target_mismatch')
        weapon=self.weapons.get(definition)
        if weapon is None:missing.append('weapon_definition')
        if missing:return {'status':'waiting_evidence','missing':missing,'payload':None}
        observed_capabilities=observed_capabilities or {}
        if not isinstance(observed_capabilities,dict) or any(type(v) is not bool for v in observed_capabilities.values()):
            raise ValueError('observed capabilities must be explicit booleans')
        if set(observed_capabilities)-{'element','fp'}:raise ValueError('unknown capability evidence')
        observed_actions=observed_actions or {}
        if not isinstance(observed_actions,dict) or any(type(v) is not bool for v in observed_actions.values()):
            raise ValueError('observed actions must be explicit booleans')
        profile=resolve_loaded_capabilities(weapon)
        if observed_weapon_skill_id is not None and type(observed_weapon_skill_id) is not int:
            raise ValueError('observed weapon skill must be an integer')
        # A random skill table is not proof of the skill selected for this item.
        skill=profile['weapon_skill_id']
        if weapon.get('swordArtsTableId',-1)!=-1 or (custom is not None and custom.get('swordArtsTableId',-1)!=-1):
            skill=None
        if observed_weapon_skill_id is not None:skill=observed_weapon_skill_id
        capabilities=set(profile['capabilities']);actions=profile['actions']
        for name,value in observed_actions.items():
            if name not in actions:raise ValueError('unknown action evidence')
            actions[name]={'supported':value,'reason':'verified observation supplied by A'}
        for name in ('element','fp'):
            if name in observed_capabilities:
                if observed_capabilities[name]:capabilities.add(name)
                elif name in capabilities:raise ValueError('observed capability conflicts with weapon fields')
            elif name not in capabilities:missing.append('verified_'+name+'_capability')
        if missing:return {'status':'waiting_evidence','missing':missing,'payload':None,
                           'partial':{'capabilities':sorted(capabilities),'actions':actions}}
        return {'status':'ready','item':item,'payload':{'definition':definition,'quality':quality,
                'capabilities':{'capabilities':sorted(capabilities),'actions':actions,
                                'weapon_skill_id':skill},'source':source,
                'starter':bool(starter or source=='starter')},
                'evidence':{'profile':self.profile,'custom_id':custom_id,'source_verified_by_caller':True}}
