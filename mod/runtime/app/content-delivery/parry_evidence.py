"""Extract reviewed vanilla evidence; does not create a buff or allocate IDs."""
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parent
INPUT=ROOT/'scratch/parry-evidence'
OUTPUT=ROOT/'scratch/shield-parry-evidence.json'
SKILLS=tuple(json.loads((ROOT.parent/'release-candidate-config.json').read_text(encoding='utf-8-sig'))
             ['eventGrowthFamilies']['shield_parry_growth']['generationSkillIds'])

def load(name):return json.loads((INPUT/(name+'.json')).read_text(encoding='utf-8-sig'))

def assess_candidate(weapon_type,skill_id):
    """Only assess observed equipment/skill, never claim a successful parry."""
    if type(weapon_type) is not int:return {'status':'unknown','reason':'weapon_type_not_observed'}
    if type(skill_id) is not int:return {'status':'unknown','reason':'skill_not_observed'}
    if skill_id not in SKILLS:return {'status':'unknown','reason':'skill_semantics_unverified'}
    return {'status':'candidate','reason':'approved_weapon_parry_skill; success_not_observed'}

def main():
    arts={r['ID']:r for r in load('SwordArtsParam')}
    sp={r['ID']:r for r in load('SpEffectParam')}
    weapon={r['ID']:r for r in load('EquipParamWeapon')}
    text=load('texts')
    names={e['id']:e['text'] for e in text['zhocn/ArtsName.fmg']}
    arts_info={e['id']:e['text'] for e in text['zhocn/ArtsCaption.fmg']}
    assert all(i in arts and i in names and i in arts_info for i in SKILLS)
    assert weapon[30000000]['wepType']==65 and weapon[30000000]['swordArtsParamId']==303
    assert weapon[30000000]['enableParry']==0
    assert all(abs(sp[i]['physicsAttackRate']-x)<1e-6 for i,x in ((8420000,1.17),(8420001,1.20),(8420002,1.23)))
    assert sp[8420000]['magicSubCategoryChange1']==103
    assert sp[8652100]['stateInfo']==2207 and sp[8652101]['invocationConditionsStateChange1']==2207
    assert sp[8652101]['replaceSpEffectId']==8652102 and sp[8652102]['effectEndurance']==10
    assert abs(sp[8652102]['neutralDamageCutRate']-.86)<1e-6
    assert sp[8350400]['stateInfo']==2088 and sp[8350410]['invocationConditionsStateChange1']==2088
    skills=[{'id':i,'name':names[i],'description':arts_info[i],
             'swordArtsType':arts[i]['swordArtsType']} for i in SKILLS]
    examples=[]
    for ident,name in ((30000000,'小圆盾'),(30090000,'铁铆钉木盾'),(31330000,'熨斗形盾'),(1020000,'格挡匕首')):
        row=weapon[ident]
        examples.append({'id':ident,'name':name,**{k:row[k] for k in ('wepType','enableParry','enableGuard','swordArtsParamId','swordArtsTableId')},
                         'draftCandidate':assess_candidate(row['wepType'],row['swordArtsParamId'])})
    result={'status':'research-only-not-in-pool','source':load('source'),
            'intent':'shield-weapon-skill-successful-parry','growthValues':None,
            'skillExamples':skills,'weaponExamples':examples,
            'knownReferences':[
              {'kind':'normal-guard-not-parry','attach':8652100,'listener':8652100,'stateInfo':2207,
               'conditional':8652101,'output':8652102,'damageMultiplier':sp[8652102]['neutralDamageCutRate'],
               'durationSeconds':sp[8652102]['effectEndurance'],'note':'成功防御后减伤；不证明成功弹反'},
              {'kind':'guard-counter-not-parry','effects':[8420000,8420001,8420002],
               'attackMultipliers':[sp[i]['physicsAttackRate'] for i in (8420000,8420001,8420002)],
               'magicSubCategoryChange1':103,'note':'仅防御反击动作伤害；不是成功弹反后常驻增伤'},
              {'kind':'parry-magic-retaliation-candidate','attach':8350400,'listener':8350400,'stateInfo':2088,
               'conditional':[8350401,8350410],'outputs':[8350402,8350411],
               'note':'文本为格挡消除魔法并反击；不能证明所有近战弹反使用相同事件或产生永久攻成长'},
              {'kind':'executor-exclusion-probes','effects':[707030,707055,707056],
               'note':'执行者技艺的候选效果；仅作为排除对照，不作为盾牌成功事件'}],
            'eventProposal':{'status':'coordinator-contract-change-required','type':'shield.parry_succeeded',
              'requiredEvidence':['run','player','stable_item','shield_identity','skill_id','confirmed_success',
                                  'not_executor_skill','stable_event_id','actor_epoch'],
              'notes':'A must identify a genuine success; input press, guard, projectile deflection or animation alone is insufficient. B owns counting, deduplication, lifecycle and reward.'},
            'unknowns':['No native parry-success permanent attack growth effect or magnitude established.',
                        '2088 and 2207 have not been proven equivalent to the requested shield melee parry event.',
                        'Whether every supported skill and spell/projectile deflection qualifies requires event evidence and coordinator decision.',
                        'Attack growth values and attachment/ID allocation are not specified.']}
    OUTPUT.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print('6 native skills, 4 equipment examples, 4 comparison chains; no buff generated')

if __name__=='__main__':main()
