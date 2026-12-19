"""Logical field semantics, independent of shop items, native IDs and parameter rows.

All magnitudes and conditions come from release-candidate-config.json. Content
generators may consume these descriptors; runtime resource resolution belongs to C.
"""
import math

from darknight_growth import benefit as darknight_benefit
from growth_transition import family_caps,family_rule
from negative_pool import ATTRIBUTES
from growth_events import PARRY_EVENT,SHIELD_PARRY_FAMILY

ATTACK=('physicsAttackRate','magicAttackRate','fireAttackRate','thunderAttackRate','darkAttackRate')
PHYSICAL=('neutralDamageCutRate','slashDamageCutRate','blowDamageCutRate','thrustDamageCutRate')
ELEMENT=('magicDamageCutRate','fireDamageCutRate','thunderDamageCutRate','darkDamageCutRate')
ROLES=((3,4),(0,2),(2,4),(4,5),(0,3),(6,7),(1,5),(4,7),(5,7),(3,6))
ACTIONS={5:'spell',6:'sorcery',7:'skill_fp',8:'guard_counter',9:'critical',10:'charged',
         11:'jump',23:'incantation',25:'dual_wield',26:'two_hand',27:'first_light',29:'sprint',30:'roll'}


def descriptors(config):
    fields={0:('maxHpRate',),1:('maxMpRate',),2:('maxStaminaRate',),3:ATTACK,
            4:ATTACK[:1],5:ATTACK[1:],6:ATTACK,7:ATTACK,8:ATTACK,9:ATTACK,
            10:ATTACK,11:ATTACK,12:PHYSICAL,23:ATTACK,24:ELEMENT,25:ATTACK,
            26:ATTACK,27:ATTACK,28:ATTACK+('randomChanceValue',),29:ATTACK,30:ATTACK,
            31:ATTACK,32:PHYSICAL+ELEMENT,33:ATTACK,'prosthesis':ATTACK}
    for i,pair in enumerate(ROLES,13):fields[i]=tuple(ATTRIBUTES[j] for j in pair)
    filters={}
    # Preserve existing native action/spell conditions. The two HP families and
    # combo are evaluated from observations by the core, not another listener.
    for i,state,subcategory in ((5,0,0),(6,71,0),(7,0,112),(8,0,103),
                               (9,367,0),(10,0,100),(11,0,102),(23,71,0),
                               (25,0,125),(26,0,124),(27,0,119),(28,2121,0),
                               (29,0,127),(30,0,128)):
        f=dict(stateInfo=state,wepParamChange=0,magParamChange=0,miracleParamChange=0,
               shamanParamChange=0,throwAttackParamChange=0,
               magicSubCategoryChange1=subcategory,magicSubCategoryChange2=0)
        if i==5:f.update(magParamChange=1,miracleParamChange=1,shamanParamChange=1)
        if i==6:f.update(wepParamChange=3,magParamChange=1)
        if i==23:f.update(wepParamChange=3,miracleParamChange=1)
        if i==7:f['magicSubCategoryChange2']=111
        if i==9:f['throwAttackParamChange']=1
        if i>=25:
            f.update(magicSubCategoryChange3=0,effectTargetEnemy=0 if i==27 else 1,
                     bCurrHPIndependeMaxHP=1 if i==27 else 0,
                     isUseAtkParamAtkPowerCorrect=1 if i in (25,26) else 0,playerHandValue=3)
        if i==28:f.update(magParamChange=1,miracleParamChange=1,shamanParamChange=1)
        if i==30:f['magicSubCategoryChange2']=129
        filters[i]=f
    filters[33]=dict(magicSubCategoryChange1=105,magicSubCategoryChange2=113,magicSubCategoryChange3=118)
    result={}
    for i,keys in fields.items():
        d=dict(archetype=i,fields={k:(-1 if k in PHYSICAL+ELEMENT else 1) for k in keys},
               filters=filters.get(i,{}),temporary=i=='prosthesis')
        if i in (31,32):d['condition']=config['archetypes'][i]['condition']
        result[str(i)]=d
    for key,rule in config.get('eventGrowthFamilies',{}).items():
        if key!=SHIELD_PARRY_FAMILY or rule.get('growthEvent')!=PARRY_EVENT:
            raise ValueError('Configured event growth family is unsupported; do not omit its branch')
        family_caps(config,key)
        for kind in ('blessing','twilight'):
            values=rule.get(kind)
            if (not isinstance(values,list) or len(values)!=3 or
                any(type(values[q]) not in (int,float) or not math.isfinite(values[q]) or values[q]<=0
                    for q in ((0,1,2) if kind=='blessing' else (1,2)))):
                raise ValueError('Configured event family magnitudes are incomplete')
        if type(rule.get('darknightReferenceCount')) is not int or rule['darknightReferenceCount']<=0:
            raise ValueError('Configured event family needs a real darknight reference count')
        result[key]=dict(archetype=key,fields={k:1 for k in ATTACK},filters={},temporary=False,growthEvent=PARRY_EVENT)
    return result


def capability_set(value):
    if value is None:raise ValueError('Resolved weapon capabilities required')
    if isinstance(value,list) and all(isinstance(x,str) for x in value):return set(value)
    if isinstance(value,dict):return set(value.get('capabilities',[]))
    raise ValueError('Capabilities must be a list or an explicit action profile')


def eligible_archetypes(config,capabilities):
    caps=capability_set(capabilities)
    result=[]
    for key in descriptors(config):
        i=int(key) if key.isdecimal() else key
        skills=config.get('eventGrowthFamilies',{}).get(key,{}).get('generationSkillIds')
        if skills is not None:
            skill=capabilities.get('weapon_skill_id') if isinstance(capabilities,dict) else None
            if type(skill) is not int or skill not in skills:continue
        action=ACTIONS.get(i)
        if action:
            if isinstance(capabilities,dict):
                evidence=capabilities.get('actions',{}).get(action,{})
                # Only an explicitly unsupported action is excluded. Unknown
                # evidence is kept visible; preference weights remain paused.
                if evidence.get('supported') is False:continue
            elif action=='spell':
                if not caps.intersection({'sorcery','incantation','spell'}):continue
            elif action not in caps:continue
        result.append(i)
    return result


def curve_ratio(config,kills,cap):
    t=min(kills,cap)/cap
    for (x,y),(xx,yy) in zip(config['curve'],config['curve'][1:]):
        if x<=t<=xx:return y+(yy-y)*(t-x)/(xx-x)
    raise ValueError('Growth curve must cover zero through one')


def positive_fields(config,descriptor,kind,quality,kills,*,combo_stage=0):
    i=descriptor['archetype'];q=min(quality,2)
    if i=='prosthesis':
        rule=config['prosthesisBlessing']
        peak=(rule['darknightCeiling'] if kind=='darknight' else
              rule['twilightCeilings'][('white','blue','purple')[q]] if kind=='twilight' else rule['ceilings'][q])
        value=peak*rule['stageRatio'][combo_stage-1]/rule['stageRatio'][-1] if combo_stage else 0
    elif not kills:return {}
    elif kind=='darknight':value=darknight_benefit(config,i,kills)['benefit']
    else:
        maximum=family_rule(config,i)['twilight' if kind=='twilight' else 'blessing'][q]
        value=maximum*curve_ratio(config,kills,family_caps(config,i)[q])
    # Character points and randomChanceValue are integer native fields. The
    # underlying darknight curve remains fractional; only the actual native
    # projection follows the same floor policy used by non-darknight tiers.
    if type(i) is int and (13<=i<=22 or i==28):
        value=max(1,math.floor(value+1e-8))
        if i==28 and kind=='darknight':value=min(99,value)
    if not value:return {}
    fields={}
    for key,direction in descriptor['fields'].items():
        if key.startswith('add') or key=='randomChanceValue':fields[key]=value
        elif i==28:fields[key]=2 # Only the chance grows, including in darknight.
        else:fields[key]=1+direction*value/100
    return fields


def retain(descriptor,fields,floor):
    result=dict(fields)
    for key,value in floor.items():
        if key in result:result[key]=(min if descriptor['fields'][key]<0 else max)(result[key],value)
    return result
