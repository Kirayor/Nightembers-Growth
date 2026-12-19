"""Nightembers contract-v1 reducer and durable outbox. No process or memory access.

GameplayCore is the production rule entry for both game events and replay. The
same SQLite database must follow a run across reconnects and item transfers.
Only acknowledge(origin='game') can record verified game application.
"""
from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path
import secrets
import sqlite3
import sys
import uuid

FLOW=Path(__file__).resolve().parent.parent/'reinforcement-flow'
if str(FLOW) not in sys.path:sys.path.insert(0,str(FLOW))
from archetypes import (ATTACK,PHYSICAL,ELEMENT,capability_set,descriptors,
                        eligible_archetypes,positive_fields,retain)
from flask_ailments import on_flask
from growth_events import (PARRY_EVENT,SHIELD_PARRY_FAMILY,classify_parry,credit_held_growth,growth_limit,growth_event)
from negative_pool import ATTRIBUTES,select,select_special,prepare_native_config
from rescue_penalty import RescuePenalty
from upgrade_policy import draw_kind

QUALITY={'white':0,'blue':1,'purple':2,'gold':3}
ATTRIBUTE_NAMES=('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')
CONTRACT=json.loads((FLOW.parent/'delivery/contract.json').read_text(encoding='utf-8-sig'))
TYPES=CONTRACT['event']['types']
NATIVE_QUALITY_POLICY=('project mapping: native base variant at blue, same-trigger stronger native variant at purple; '
                       'single variant reused; no invented values or claim of native rarity mapping')
RUNE_OPPORTUNITY_POLICY=dict(chanceNumerator=8,chanceDenominator=100,cooldownThresholdMs=1200,
    cooldownComparison='strictly-greater',initialClock='confirmed-carried-since',
    rebindClock='reset-on-confirmed-binding-change',unequipClock='reset-when-no-carried-source')


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def same_settings_compatible(saved,current):
    """Allow only explicitly approved, one-way changes to persisted settings."""
    try:
        old=json.loads(saved);new=json.loads(current)
        old_family=old['config']['eventGrowthFamilies'][SHIELD_PARRY_FAMILY]
        new_family=new['config']['eventGrowthFamilies'][SHIELD_PARRY_FAMILY]
        old_name=old_family['name'];new_name=new_family['name']
        if not isinstance(old_name,str) or not isinstance(new_name,str):return False
        del old_family['name'];del new_family['name']
        old_growth=old['config']['growthIdentity'];new_growth=new['config']['growthIdentity']
        key='equipmentEffectScope'
        if key not in old_growth and new_growth.get(key)=='six-equipped-slots-including-backups':
            del new_growth[key]
        old_policy=old['config']['ordinaryNegativePolicy'];new_policy=new['config']['ordinaryNegativePolicy']
        previous=['hp','fp','stamina','physical_taken','element_taken','element_attack','fp_cost','runes','resistance']
        retired=['element_attack','fp_cost']
        prior_inactive=['physical_attack','stamina_cost','recovery','single_attribute']
        expansion={'catalog':'content-delivery/scratch/native-ordinary-20261108/native-ordinary-catalog.json',
            'preserveNativeTriggerConditions':True,'preserveNativeText':True,
            'newMagnitudePolicy':'retain-native-values-and-variants',
            'existingMagnitudePolicy':'retain-approved-seven-static-categories',
            'legacySavedSelectionPolicy':'preserve-without-redraw','status':'implementation-in-progress'}
        if new_policy.get('nativeExpansion',{}).get('qualityMappingPolicy')==NATIVE_QUALITY_POLICY:
            expansion['qualityMappingPolicy']=NATIVE_QUALITY_POLICY
        if (old_policy.get('activeGeneralKeys')==previous and
            old_policy.get('inactiveUnconfirmedKeys')==prior_inactive and 'nativeExpansion' not in old_policy and
            new_policy.get('activeGeneralKeys')==[v for v in previous if v not in retired] and
            new_policy.get('inactiveUnconfirmedKeys')==prior_inactive+retired and
            new_policy.get('nativeExpansion')==expansion):
            new_policy['activeGeneralKeys']=previous
            new_policy['inactiveUnconfirmedKeys']=prior_inactive
            del new_policy['nativeExpansion']
        return canonical(old)==canonical(new)
    except (KeyError,TypeError,ValueError):
        return False


def native_ordinary_migration(saved,current):
    """Approve the one-way switch from the two known old pools to C's pool.

    The new canonical settings are committed after this check so future catalog
    changes cannot silently change the meaning of previously selected keys.
    """
    try:
        old=json.loads(saved);new=json.loads(current)
        old_family=old['config']['eventGrowthFamilies'][SHIELD_PARRY_FAMILY]
        new_family=new['config']['eventGrowthFamilies'][SHIELD_PARRY_FAMILY]
        if not isinstance(old_family.get('name'),str) or not isinstance(new_family.get('name'),str):return False
        del old_family['name'];del new_family['name']
        old_growth=old['config']['growthIdentity'];new_growth=new['config']['growthIdentity']
        if 'equipmentEffectScope' not in old_growth and new_growth.get('equipmentEffectScope')=='six-equipped-slots-including-backups':
            del new_growth['equipmentEffectScope']
        op=old['config']['ordinaryNegativePolicy'];np=new['config']['ordinaryNegativePolicy']
        old_nine=['hp','fp','stamina','physical_taken','element_taken','element_attack','fp_cost','runes','resistance']
        seven=['hp','fp','stamina','physical_taken','element_taken','runes','resistance']
        inactive=['physical_attack','stamina_cost','recovery','single_attribute']
        original=op.get('activeGeneralKeys')==old_nine and op.get('inactiveUnconfirmedKeys')==inactive and 'nativeExpansion' not in op
        interim=op.get('activeGeneralKeys')==seven and op.get('inactiveUnconfirmedKeys')==inactive+['element_attack','fp_cost']
        if interim:
            old_exp={'catalog':'content-delivery/scratch/native-ordinary-20261108/native-ordinary-catalog.json',
                'preserveNativeTriggerConditions':True,'preserveNativeText':True,
                'newMagnitudePolicy':'retain-native-values-and-variants',
                'existingMagnitudePolicy':'retain-approved-seven-static-categories',
                'legacySavedSelectionPolicy':'preserve-without-redraw','status':'implementation-in-progress'}
            if op.get('nativeExpansion',{}).get('qualityMappingPolicy')==NATIVE_QUALITY_POLICY:
                old_exp['qualityMappingPolicy']=NATIVE_QUALITY_POLICY
            interim=op.get('nativeExpansion')==old_exp
        if not (original or interim) or np.get('inactiveUnconfirmedKeys')!=inactive+['element_attack','fp_cost']:return False
        exp=np.get('nativeExpansion',{});active=np.get('activeGeneralKeys');candidates=exp.get('resolvedCandidates')
        if (not isinstance(active,list) or not isinstance(candidates,list) or not candidates or
            any(not isinstance(v,dict) or not isinstance(v.get('key'),str) for v in candidates)):
            return False
        names=[v['key'] for v in candidates]
        fingerprint=exp.get('catalogFingerprint')
        if (len(active)!=len(set(active)) or set(active)!=set(seven+names) or
            any(not name.startswith('native.') for name in names) or len(set(names))!=len(names) or
            not isinstance(fingerprint,str) or len(fingerprint)!=64 or any(c not in '0123456789abcdef' for c in fingerprint) or
            exp.get('preserveNativeTriggerConditions') is not True or exp.get('preserveNativeText') is not True or
            exp.get('newMagnitudePolicy')!='retain-native-values-and-variants' or
            exp.get('existingMagnitudePolicy')!='retain-approved-seven-static-categories' or
            exp.get('qualityMappingPolicy')!=NATIVE_QUALITY_POLICY or
            not isinstance(exp.get('status'),str) or not exp['status'] or
            exp.get('legacySavedSelectionPolicy')!='preserve-without-redraw'):
            return False
        old_common=copy.deepcopy(op);new_common=copy.deepcopy(np)
        for part in ('activeGeneralKeys','inactiveUnconfirmedKeys','nativeExpansion'):
            old_common.pop(part,None);new_common.pop(part,None)
        if canonical(old_common)!=canonical(new_common):return False
        # Only this approved policy changes; all numeric rules, descriptors,
        # other config keys, and identity semantics remain exact.
        old['config']['ordinaryNegativePolicy']=copy.deepcopy(np)
        return canonical(old)==canonical(new)
    except (KeyError,TypeError,ValueError):return False


def rune_opportunity_migration(saved,current):
    """Only add the exact approved opportunity policy to prior settings."""
    try:
        old=json.loads(saved);new=json.loads(current)
        before=old['config']['darknightSpecialCosts']['attackRuneLoss']
        after=new['config']['darknightSpecialCosts']['attackRuneLoss']
        if 'opportunityPolicy' in before or canonical(after.get('opportunityPolicy'))!=canonical(RUNE_OPPORTUNITY_POLICY):return False
        del after['opportunityPolicy'];stripped=canonical(new)
        return saved==stripped or same_settings_compatible(saved,stripped) or native_ordinary_migration(saved,stripped)
    except (KeyError,TypeError,ValueError):return False


def quality(value):
    if isinstance(value,str) and value in QUALITY:return QUALITY[value]
    if type(value) is int and value in range(4):return value
    raise ValueError('Quality must be white/blue/purple/gold or integer 0..3')


def upgrade_transition(before,after,route=None):
    """Shared pure preflight; no draw, persistence, or affix transition."""
    before=quality(before);after=quality(after)
    if route=='king':
        if not 0<=before<3 or after!=3:raise ValueError('King upgrade must end at gold')
    elif route is not None or after<=before:raise ValueError('Upgrade must increase quality')
    return before,after


def affix_quality(value):
    q=quality(value)
    if q>2:raise ValueError('Affix quality must be white, blue or purple')
    return q


def resource_values(resources):
    """Accept scalar hook facts or A's {current,maximum,reason} observations."""
    if not isinstance(resources,dict):raise ValueError('Actual resource observations required')
    result={}
    for key,value in resources.items():
        if isinstance(value,dict):
            result[key]=value.get('current')
            if key!='runes':result['max_'+key]=value.get('maximum')
        else:result[key]=value
    if any(value is not None and (isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<0) for value in result.values()):
        raise ValueError('Invalid resource observation')
    return result


def baseline_attributes(value):
    if value is None:return None
    if not isinstance(value,dict):raise ValueError('Eight baseline attribute observations required')
    result={}
    for field,name in zip(ATTRIBUTES,ATTRIBUTE_NAMES):
        raw=value.get(field,value.get(name))
        if isinstance(raw,dict):raw=raw.get('value')
        if raw is None:return None
        if type(raw) is not int or not 1<=raw<=99:raise ValueError('Baseline attributes must be observed integers 1..99')
        result[field]=raw
    return result


class Dependency(Exception):
    """An out-of-order event is durable but cannot yet be reduced."""


class GameplayCore:
    EQUIPMENT_PRESENCE_VERSION=1

    def __init__(self,path,config=None,*,archetype_descriptors=None,randbelow=secrets.randbelow):
        if config is None:
            config=json.loads((FLOW.parent/'release-candidate-config.json').read_text(encoding='utf-8-sig'))
        self.config=copy.deepcopy(config)
        self.growth_scope=self.config['growthIdentity'].get('counterScope','run/player/positive-archetype')
        if self.growth_scope not in ('run/player/positive-archetype','run/durable-item'):
            raise ValueError('Unsupported growth counter scope')
        self.per_item_growth=self.growth_scope=='run/durable-item'
        policy=self.config['growthIdentity']
        if self.per_item_growth:
            required=dict(mode='per-weapon-v1',sameFamilyBenefit='multiply-rates-add-points-union-probability',
                deduplicateGrowthPerItem=True,drop='stop-effects-retain-item-growth-for-run',
                death='preserve-all-item-growth-and-upgrade-floors-for-run',
                transfer='growth-and-upgrade-floor-follow-item-former-owner-death-does-not-clear',
                probabilityAggregation='one-minus-product-of-complements-single-double-damage',
                damageReductionAggregation='multiply-incoming-damage-rates-strictly-positive',
                legacySharedProgress='new-database-only-no-copy-migration')
            if any(policy.get(k)!=v or type(policy.get(k)) is not type(v) for k,v in required.items()):
                raise ValueError('Unsupported per-item growth policy')
        elif policy.get('mode') not in (None,'shared-family-v1'):
            raise ValueError('Growth mode and counter scope conflict')
        elif policy.get('sameFamilyBenefit')!='maximum-not-multiply':
            raise ValueError('Unsupported shared-family growth policy')
        prepare_native_config(self.config,FLOW.parent)
        opportunity=self.config['darknightSpecialCosts']['attackRuneLoss'].get('opportunityPolicy')
        if opportunity is not None and canonical(opportunity)!=canonical(RUNE_OPPORTUNITY_POLICY):raise ValueError('Unsupported rune opportunity policy')
        if self.config['delivery']['revision']!=CONTRACT['revision']:raise ValueError('Config/contract revision mismatch')
        self.descriptors=copy.deepcopy(archetype_descriptors or descriptors(self.config))
        if SHIELD_PARRY_FAMILY in self.descriptors and PARRY_EVENT not in TYPES:
            raise ValueError('Configured shield parry family requires the shared parry event contract')
        self.randbelow=randbelow
        self.db=sqlite3.connect(path)
        self.db.row_factory=sqlite3.Row
        self.db.executescript('''
          CREATE TABLE IF NOT EXISTS core_settings (id INTEGER PRIMARY KEY,data TEXT,instance TEXT);
          CREATE TABLE IF NOT EXISTS core_runs (run TEXT PRIMARY KEY,state TEXT);
          CREATE TABLE IF NOT EXISTS core_team_bootstrap (run TEXT PRIMARY KEY,body TEXT);
          CREATE TABLE IF NOT EXISTS core_team_progress (run TEXT,account TEXT,body TEXT,PRIMARY KEY(run,account));
          CREATE TABLE IF NOT EXISTS core_team_reports (run TEXT,account TEXT,id TEXT,body TEXT,PRIMARY KEY(run,account,id));
          CREATE TABLE IF NOT EXISTS core_team_decision_archive (run TEXT,account TEXT,key TEXT,body TEXT,PRIMARY KEY(run,account,key));
          CREATE TABLE IF NOT EXISTS core_events (ordinal INTEGER PRIMARY KEY AUTOINCREMENT,
            run TEXT,event TEXT,input TEXT,time_ms INTEGER,sequence INTEGER,UNIQUE(run,event));
          CREATE TABLE IF NOT EXISTS core_decisions (run TEXT,key TEXT,request TEXT,result TEXT,PRIMARY KEY(run,key));
          CREATE TABLE IF NOT EXISTS core_intents (ordinal INTEGER PRIMARY KEY AUTOINCREMENT,
            run TEXT,player TEXT,source TEXT,body TEXT,origin TEXT,ack TEXT,current INTEGER);
          CREATE TABLE IF NOT EXISTS core_projection (run TEXT,player TEXT,source TEXT,payload TEXT,
            intent_id TEXT,PRIMARY KEY(run,player,source));
          CREATE TABLE IF NOT EXISTS core_actions (run TEXT,key TEXT,intent_id TEXT,PRIMARY KEY(run,key));
        ''')
        settings=canonical(dict(schema=1,config=self.config,descriptors=self.descriptors))
        old=self.db.execute('SELECT * FROM core_settings WHERE id=1').fetchone()
        # Old packages applied both condition multipliers in code. Preserve that
        # exact gameplay value when comparing an existing run with the new config.
        cost_settings_updated=False
        if old and old['data']!=settings:
            prior=json.loads(old['data'])
            costs=prior['config']['darknightSpecialCosts']
            current=self.config['darknightSpecialCosts']
            if ('currentFpPercent' not in costs['flaskFpLoss'] and
                    current['flaskFpLoss'].get('currentFpPercent')==30 and costs['flaskFpLoss'].get('deductPoints')==30):
                costs['flaskFpLoss']['currentFpPercent']=30
                cost_settings_updated=True
            for key in ('full_hp_attack','partial_fp_attack'):
                if key not in costs and current.get(key,{}).get('attackMultiplier')==0.95:
                    costs[key]={'attackMultiplier':0.95,'status':'rules-and-codec-tested'}
                    cost_settings_updated=True
            for key,field,previous,replacement in (
                    ('flaskFpLoss','status','specified-not-connected','rules-and-codec-tested'),
                    ('runeBurden','status','specified-not-connected','rules-and-codec-tested'),
                    ('newGracePenalty','gracesPerStep',2,1),
                    ('newGracePenalty','maximumPenalty',0.08,0.10),
                    ('nearbyAilmentBacklash','attackMultiplier',0.9,0.93),
                    ('nearbyAilmentBacklash','incomingDamageMultiplier',1.1,1.0),
                    ('rescueHpPenalty','status','offline-state-tested-native-output-unwired','local-output-codec-tested-team-gameplay-unverified'),
                    ('rescueHpPenalty','runtimeAdapterImplemented',False,True)):
                if costs.get(key,{}).get(field)==previous and current.get(key,{}).get(field)==replacement:
                    costs[key][field]=replacement
                    cost_settings_updated=True
            if cost_settings_updated:
                old=dict(old,data=canonical(prior))
        # The solo test package changed only the odds of future upgrade decisions.
        solo_odds_migrate=False
        if old and old['data']!=settings:
            prior=json.loads(old['data'])
            odds=prior['config']['reinforcement']
            for key,previous,target in (('blessing_to_blue',{'blessing':50,'twilight':50},'twilight'),
                                        ('blessing_to_purple',{'blessing':50,'twilight':50},'twilight'),
                                        ('twilight_to_purple',{'twilight':40,'darknight':60},'darknight')):
                if odds.get(key)!=previous:break
                odds[key]={branch:100 if branch==target else 0 for branch in previous}
            else:
                solo_odds_migrate=canonical(prior)==settings
        if old and old['data']!=settings and not solo_odds_migrate:
            prior=json.loads(old['data'])
            drops=prior['config'].get('formalDistribution',{})
            new_weights=self.config.get('formalDistribution',{}).get('directQualityWeights')
            tiers=('white','blue','purple','gold')
            if (drops.get('appearancePercent')==100 and
                drops.get('directQualityWeights')=={k:{'blessing':100} for k in tiers} and
                new_weights==dict(white={'blessing':100},blue={'twilight':100},
                                  purple={'darknight':100},gold={'darknight':100})):
                drops['directQualityWeights']=new_weights
                solo_odds_migrate=canonical(prior)==settings
        rune_migrate=bool(old and old['data']!=settings and rune_opportunity_migration(old['data'],settings))
        if rune_migrate and self.db.execute("SELECT 1 FROM core_events WHERE json_extract(input,'$.type')='attack.rune_opportunity' LIMIT 1").fetchone():
            self.db.close();raise ValueError('Prior rune opportunity events require explicit reconciliation')
        gough_migrate=False
        if old and old['data']!=settings:
            prior=json.loads(old['data'])
            extended=json.loads(settings)
            if len(extended['config']['archetypes'])==34 and extended['config']['archetypes'][-1]['index']==33:
                extended['config']['archetypes'].pop()
                extended['descriptors'].pop('33',None)
                gough_migrate=prior==extended or same_settings_compatible(old['data'],canonical(extended))
        migrate=bool(old and old['data']!=settings and (gough_migrate or solo_odds_migrate or rune_migrate or native_ordinary_migration(old['data'],settings)))
        if old and old['data']!=settings and not migrate and not same_settings_compatible(old['data'],settings):
            self.db.close()
            raise ValueError('Persisted gameplay rules differ; explicit migration or a new database is required')
        self.instance=old['instance'] if old else str(uuid.uuid4())
        self.db.execute('INSERT OR IGNORE INTO core_settings VALUES(1,?,?)',(settings,self.instance))
        if migrate or cost_settings_updated:self.db.execute('UPDATE core_settings SET data=? WHERE id=1',(settings,))
        self.db.commit()

    def close(self):self.db.close()

    def bootstrap_team_growth(self,binding,checkpoints):
        """Import an immutable shared replay base; caller owns execution handover.

        No native receipts or execution acknowledgements are imported. Returned
        intents remain plans until the existing external adapter admits them.
        """
        from team_growth_checkpoint import prepare
        prepared=prepare(self,binding,checkpoints);run=binding['run'];encoded=canonical(prepared)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            old=self.db.execute('SELECT body FROM core_team_bootstrap WHERE run=?',(run,)).fetchone()
            if old:
                if old[0]!=encoded:raise ValueError('Team bootstrap cannot be replaced')
            else:
                if self.db.execute('SELECT 1 FROM core_runs WHERE run=?',(run,)).fetchone() or self.db.execute('SELECT 1 FROM core_events WHERE run=?',(run,)).fetchone():
                    raise ValueError('Team bootstrap requires an unused shared run')
                self.run=run;self.state=copy.deepcopy(prepared['state']);self.actions=[]
                self.db.execute('INSERT INTO core_team_bootstrap VALUES(?,?)',(run,encoded))
                for d in prepared['decisions']:
                    self.db.execute('INSERT INTO core_decisions VALUES(?,?,?,?)',(run,d['key'],d['request'],d['result']))
                self._reconcile(self.state['origin'])
                self.db.execute('INSERT INTO core_runs VALUES(?,?)',(run,canonical(self.state)))
            self.db.commit()
        except Exception:
            self.db.rollback();raise
        return dict(aliases=prepared['aliases'],source_cursors=prepared['source_cursors'],
                    gameplay_authorized=False,**self._result(run))

    def _replay_base(self,run):
        row=self.db.execute('SELECT body FROM core_team_bootstrap WHERE run=?',(run,)).fetchone()
        return json.loads(row[0])['state'] if row else self._empty()

    def catch_up_team_growth(self,binding,report):
        """Consume a committed source report without executing native effects."""
        from team_growth_catchup import apply
        return apply(self,binding,report)

    def _load(self,run,*,before_ordinal=None):
        row=self.db.execute('SELECT state FROM core_runs WHERE run=?',(run,)).fetchone()
        if not row:return None
        state=json.loads(row['state']);seen=state.setdefault('parry_seen',{})
        if state.get('native_growth_scope_version')!=2:
            # Legacy single-player journals keyed receipts by local native ID.
            # Preserve their exact owner and credit when joining a shared reducer.
            scoped={}
            for trigger,fingerprint in state.get('native_growth_seen',{}).items():
                owner=json.loads(fingerprint)['player']
                scoped[canonical([owner,trigger])]=fingerprint
            state['native_growth_seen']=scoped;state['native_growth_scope_version']=2
        missing={key for key,team in state['teams'].items() if 'grace_history_known' not in team}
        if missing:
            # Recover only snapshots that were reduced, including valid empty
            # snapshots. Buffered events are not evidence of a known history.
            known={key for key in missing if state['teams'][key]['graces']}
            buffered={entry['id'] for entry in state.get('buffered',[])}
            players={};started=False
            query='SELECT input FROM core_events WHERE run=?'
            args=[run]
            if before_ordinal is not None:query+=' AND ordinal<?';args.append(before_ordinal)
            query+=' ORDER BY time_ms,COALESCE(sequence,ordinal),ordinal'
            for record in self.db.execute(query,args):
                event=json.loads(record['input']);kind=event['type'];player=event['player'];team=event.get('team')
                if kind=='session.start':
                    started=True
                    for member in event['payload'].get('players',[player]):
                        mid=member['id'] if isinstance(member,dict) else member
                        tid=member.get('team',team) if isinstance(member,dict) else team
                        players[mid]=tid if tid is not None else players.get(mid,mid)
                elif not started:continue
                players[player]=team if team is not None else players.get(player,player)
                if kind=='grace.snapshot' and event['id'] not in buffered:
                    known.add(players[player])
            for key in missing:state['teams'][key]['grace_history_known']=key in known
        if 'native_proc_seen' not in state:
            # Old journals predate semantic trigger deduplication. Preserve
            # their history without redelivering any previously seen trigger.
            history={}
            query='SELECT input FROM core_events WHERE run=?'
            args=[run]
            if before_ordinal is not None:query+=' AND ordinal<?';args.append(before_ordinal)
            for record in self.db.execute(query+' ORDER BY ordinal',args):
                event=json.loads(record['input'])
                if event.get('type')!='attack.native_proc':continue
                data=event.get('payload',{});trigger=data.get('native_trigger');success=data.get('native_success');balance=data.get('balance')
                if not self._valid_native_trigger(trigger) or type(success) is not bool or type(balance) is not int or balance<0:continue
                fingerprint=canonical(dict(player=event['player'],native_success=success,balance=balance))
                if trigger in history and history[trigger]!=fingerprint:history[trigger]=None
                else:history[trigger]=fingerprint
            state['native_proc_seen']=history
        # Older states kept the resolution journal per player. Consolidate it
        # without changing counts; an already-conflicting history needs review.
        for player,data in state['players'].items():
            for key,encoded in data.pop('parry_seen',{}).items():
                fact=json.loads(encoded)
                if not isinstance(fact,dict) or fact.get('player',player)!=player:
                    raise ValueError('Invalid legacy parry resolution ownership')
                fingerprint=canonical(fact|{'player':player})
                if key in seen and seen[key]!=fingerprint:
                    raise ValueError('Conflicting legacy parry resolution across players; explicit review required')
                seen[key]=fingerprint
        for item,weapon in state['weapons'].items():
            if weapon['affix'] is None:
                weapon.setdefault('affix_quality',None)
            elif 'affix_quality' not in weapon:
                tier=self._legacy_affix_quality(run,item,weapon)
                if tier is None and state.get('origin')=='replay':
                    generated=self.db.execute('SELECT 1 FROM core_decisions WHERE run=? AND key=?',(run,'generated:'+item)).fetchone()
                    imported=self.db.execute('SELECT request FROM core_decisions WHERE run=? AND key=?',(run,'imported:'+item)).fetchone()
                    if generated or imported and json.loads(imported['request']).get('affix_quality') is not None:
                        raise ValueError('Persisted affix quality decisions are inconsistent; explicit reconciliation required')
                    tier=min(weapon['quality'],2) # Compatibility for legacy replay imports without tier evidence.
                if tier is None:raise ValueError('Legacy native item lacks verified affix_quality; explicit reconciliation required')
                weapon['affix_quality']=tier
            if weapon['affix'] is not None:
                tier=affix_quality(weapon['affix_quality'])
                if tier>min(weapon['quality'],2):raise ValueError('Affix quality exceeds the saved weapon quality')
        return state

    def _legacy_affix_quality(self,run,item,weapon):
        """Recover an old tier only from saved generation or explicit import evidence."""
        generated=self.db.execute('SELECT request,result FROM core_decisions WHERE run=? AND key=?',
                                  (run,'generated:'+item)).fetchone()
        imported=self.db.execute('SELECT request,result FROM core_decisions WHERE run=? AND key=?',
                                 (run,'imported:'+item)).fetchone()
        decision=generated or imported
        if decision is None:return None
        request=json.loads(decision['request']);current=json.loads(decision['result'])
        if current is None:return None
        start=quality(request['quality'])
        if start>weapon['quality']:return None
        if generated:
            tier=min(start,2)
        else:
            tier=None
            if request.get('affix_quality') is not None:
                candidate=affix_quality(request['affix_quality'])
                if (candidate<=min(start,2) and
                    self._validate_import(request['affix'],candidate,request['capabilities'])==current):tier=candidate
            for row in self.db.execute('SELECT input FROM core_events WHERE run=? ORDER BY ordinal',(run,)):
                event=json.loads(row['input']);data=event.get('payload',{})
                if (event.get('type')!='weapon.acquired' or event.get('item')!=item or
                    'affix_quality' not in data or quality(data.get('quality'))!=start or
                    data.get('affix')!=request.get('affix')):continue
                candidate=affix_quality(data['affix_quality'])
                if candidate>min(start,2):continue
                if request.get('affix_quality') is not None and request['affix_quality']!=candidate:continue
                if self._validate_import(data['affix'],candidate,data['capabilities'])==current:
                    if tier is not None and tier!=candidate:raise ValueError('Conflicting imported affix quality evidence')
                    tier=candidate
            if tier is None:return None
        previous=start
        for target in range(start+1,weapon['quality']+1):
            row=self.db.execute('SELECT request,result FROM core_decisions WHERE run=? AND key=?',
                                (run,'upgrade:'+item+':'+str(target))).fetchone()
            if row is None:continue
            upgrade=json.loads(row['request'])
            if (upgrade.get('from_quality')!=previous or upgrade.get('to_quality')!=target or
                any(upgrade.get(k)!=current.get(k) for k in ('archetype','kind','ordinary','special'))):return None
            source_tier=upgrade.get('from_affix_quality')
            if source_tier is None and tier!=min(previous,2):return None
            if source_tier is not None and source_tier!=tier:return None
            current=json.loads(row['result'])
            if target<3:tier=target
            previous=target
        return tier if previous==weapon['quality'] and current==weapon['affix'] else None

    @staticmethod
    def _empty():
        return dict(started=False,ended=False,profile=None,origin=None,players={},weapons={},teams={},parry_seen={},native_proc_seen={},rune_opportunity_seen={},
                    now_ms=0,last_order=None,buffered=[])

    @staticmethod
    def _valid_native_trigger(value):
        return isinstance(value,str) and 0<len(value)<=256 and value==value.strip() and value.isprintable()

    def _player(self,player,team=None):
        state=self.state
        if player not in state['players']:
            state['players'][player]=dict(team=team or player,epoch=0,actor_epoch=None,binding_epoch=None,kills={},
                kill_seen=[],slots={},residuals={},floors={},resources={},actual_attributes=None,
                attributes_without_nightembers=None,combo=None,backlash={},dead=False)
        p=state['players'][player]
        p.setdefault('equipment_slots',None)
        if p.get('equipment_presence') is None:p.pop('equipment_presence',None)
        if team is not None:p['team']=team
        tid=p['team']
        state['teams'].setdefault(tid,dict(graces=[],grace_history_known=False,rescue_expiries=[],rescue_seen=[],authority=None))
        return p

    def _decision(self,key,request,draw):
        row=self.db.execute('SELECT request,result FROM core_decisions WHERE run=? AND key=?',(self.run,key)).fetchone()
        encoded=canonical(request)
        if row:
            if row['request']!=encoded:
                legacy=dict(request);source_tier=legacy.pop('from_affix_quality',None)
                legacy_upgrade=(key.startswith('upgrade:') and source_tier is not None and
                    source_tier==min(legacy.get('from_quality',-1),2) and row['request']==canonical(legacy))
                legacy=dict(request);import_tier=legacy.pop('affix_quality',None)
                legacy_import=False
                if key.startswith('imported:') and row['request']==canonical(legacy):
                    saved=json.loads(row['result'])
                    if request['affix'] is None:legacy_import=import_tier is None and saved is None
                    elif import_tier is not None:
                        legacy_import=self._validate_import(request['affix'],import_tier,request['capabilities'])==saved
                if not legacy_upgrade and not legacy_import:
                    raise ValueError('Durable item decision conflicts; refusing a reroll: '+key)
            return json.loads(row['result'])
        result=draw()
        self.db.execute('INSERT INTO core_decisions VALUES(?,?,?,?)',(self.run,key,encoded,canonical(result)))
        return result

    def _affix(self,archetype,kind,q,caps,existing=None,*,config=None):
        config=self.config if config is None else config
        if str(archetype) not in self.descriptors:raise ValueError('Unknown positive archetype')
        if kind not in ('blessing','twilight','darknight'):raise ValueError('Unknown affix form')
        if (q==0 and kind!='blessing') or (q<2 and kind=='darknight'):raise ValueError('Form is invalid for quality')
        ordinary=None;special=None
        if kind!='blessing':
            descriptor=self.descriptors[str(archetype)]
            if existing and existing.get('ordinary'):
                # An existing cost keeps its first roll, including its strength.
                ordinary=copy.deepcopy(existing['ordinary'])
                if type(ordinary.get('quality')) is not int or not 1<=ordinary['quality']<=min(q,2):raise ValueError('Invalid ordinary tier')
                if ordinary.get('native_source'):
                    if ordinary['native_source']!={'key':ordinary['key'],'mode':'native_attachment_with_original_chain'}:
                        raise ValueError('Invalid persisted native ordinary identity')
            else:
                ordinary=select(descriptor,min(q,2),capability_set(caps),config,randbelow=self.randbelow)
        if kind=='darknight':
            special=copy.deepcopy(existing['special']) if existing and existing.get('special') else select_special(config,randbelow=self.randbelow)
        return dict(archetype=archetype,kind=kind,ordinary=ordinary,special=special)

    def _validate_import(self,affix,q,caps):
        """Import a verified existing draw; never select missing fields at pickup."""
        if not isinstance(affix,dict) or not {'archetype','kind','ordinary','special'}<=affix.keys():
            raise ValueError('Imported identity needs the complete fixed draw')
        a=copy.deepcopy(affix);kind=a['kind'];i=a['archetype']
        if str(i) not in self.descriptors or kind not in ('blessing','twilight','darknight'):raise ValueError('Invalid imported affix')
        if q==0 and kind!='blessing' or q<2 and kind=='darknight':raise ValueError('Invalid imported form/quality')
        if kind=='blessing':
            if a['ordinary'] is not None or a['special'] is not None:raise ValueError('Blessing has no costs')
        else:
            n=a['ordinary']
            if not n or not n.get('key'):raise ValueError('Imported ordinary cost is missing')
            cost_tier=n.get('quality',min(q,2))
            if type(cost_tier) is not int or not 1<=cost_tier<=min(q,2):raise ValueError('Invalid imported ordinary tier')
            expected=select(self.descriptors[str(i)],cost_tier,capability_set(caps),self.config,
                            existing_key=n['key'],randbelow=lambda _:(_ for _ in ()).throw(AssertionError('import draw')))
            if n.get('fields')!=expected['fields']:raise ValueError('Imported cost differs from frozen values')
            a['ordinary']=expected
        if kind=='darknight':
            s=a['special']
            if not s or s.get('key') not in self.config['specialNegativePool']['keys']:raise ValueError('Imported special cost is missing')
            if s['key']=='flask_pair':
                pair=s.get('pair',[]);pool=self.config['darknightSpecialCosts']['flaskAilments']['pool']
                if len(pair)!=2 or len(set(pair))!=2 or not set(pair)<=set(pool):raise ValueError('Invalid fixed flask pair')
        elif a['special'] is not None:raise ValueError('Only darknight has a special cost')
        return a

    def _weapon(self,event):
        item=event.get('item')
        if not isinstance(item,str) or not item:raise ValueError('Stable item ID required')
        if item not in self.state['weapons']:raise Dependency('weapon.generated or verified import required: '+item)
        return item,self.state['weapons'][item]

    def _raw(self,p,item,w):
        a=w['affix']
        if a is None:return {}
        i=a['archetype'];d=self.descriptors[str(i)]
        count=w.get('growth',0) if self.per_item_growth else p['kills'].get(str(i),0)
        fields=positive_fields(self.config,d,a['kind'],w['affix_quality'],count,combo_stage=p['combo'])
        return retain(d,fields,w.get('growth_floor',{}) if self.per_item_growth else p['floors'].get(item,{}))

    def _retain_item(self,player,item,*,include_empty=False,include_temporary=False):
        p=self._player(player);w=self.state['weapons'][item];a=w['affix']
        if not a or (self.descriptors[str(a['archetype'])].get('temporary') and not include_temporary):return
        fields=self._raw(p,item,w)
        if fields or include_empty:
            p['residuals'][item]=dict(affix=copy.deepcopy(a),quality=w['quality'],affix_quality=w['affix_quality'],fields=fields)

    def _unhold(self,player,item,*,retain_output=True):
        p=self._player(player)
        if item in p['slots'].values() and retain_output:self._retain_item(player,item)
        p['slots']={hand:i for hand,i in p['slots'].items() if i!=item}
        residual=p['residuals'].get(item)
        if residual and (not residual['fields'] or self.descriptors[str(residual['affix']['archetype'])].get('temporary')):
            p['residuals'].pop(item)

    def _unset_hand(self,player,hand):
        p=self._player(player);item=p['slots'].get(hand)
        if item is None:return
        if list(p['slots'].values()).count(item)==1:
            known_equipped=(p['equipment_slots'] is not None and item in p['equipment_slots'] or
                            p.get('equipment_presence') is not None and p['equipment_presence'].get(item) is True)
            self._retain_item(player,item,include_empty=known_equipped,include_temporary=known_equipped)
        p['slots'].pop(hand)

    def _equipment_snapshot(self,player,data):
        """Accept a complete six-slot projection of confirmed managed items.

        None means the slot or selected hand has no managed item: A must have
        established that it is empty or contains an explicitly excluded item.
        Unknown potentially managed identity must never be projected as None.
        """
        slots=data.get('equipment_slots');hands=data.get('held_slots')
        if not isinstance(slots,list) or len(slots)!=6 or any(x is not None and (not isinstance(x,str) or not x) for x in slots):
            raise ValueError('Six equipment slots with durable item IDs required')
        items=[x for x in slots if x is not None]
        if len(set(items))!=len(items):raise ValueError('Equipment slots must not duplicate an item')
        if not isinstance(hands,dict) or set(hands)!={'left','right'} or any(x is not None and x not in items for x in hands.values()):
            raise ValueError('Both selected hands must refer to equipment slots')
        p=self._player(player)
        for item in items:
            w=self.state['weapons'].get(item)
            if not w:raise Dependency('Equipment slot item identity is not yet available')
            if w['owner']!=player:raise ValueError('Equipment slot item owner mismatch')
        selected={x for x in hands.values() if x is not None}
        for item in set(p['slots'].values())-selected:
            if item in items:self._retain_item(player,item,include_empty=True,include_temporary=True)
        for item in items:
            if item not in selected and item not in p['residuals']:
                self._retain_item(player,item,include_empty=True,include_temporary=True)
        for item in list(p['residuals']):
            w=self.state['weapons'].get(item)
            if w and w['owner']==player and item not in items:p['residuals'].pop(item)
        for item in selected:p['residuals'].pop(item,None)
        p['equipment_slots']=list(slots)
        p['slots']={hand:item for hand,item in hands.items() if item is not None}
        p['equipment_presence']={item:item in items for item,w in self.state['weapons'].items() if w['owner']==player}

    def _equipment_presence(self,player,value,*,complete_slots=None):
        """Update only explicit, caller-confirmed known-item presence facts."""
        if not isinstance(value,dict) or any(not isinstance(item,str) or not item or type(present) is not bool
                                             for item,present in value.items()):
            raise ValueError('Equipment presence requires known item IDs and boolean facts')
        p=self._player(player)
        for item,present in value.items():
            w=self.state['weapons'].get(item)
            if not w:raise Dependency('Equipment presence item identity is not yet available')
            if w['owner']!=player:raise ValueError('Equipment presence item owner mismatch')
            if complete_slots is not None and (item in complete_slots)!=present:
                raise ValueError('Equipment presence conflicts with complete equipment snapshot')
            if complete_slots is None and not present and item in p['slots'].values():
                raise ValueError('Absent equipment cannot be currently held')
        if complete_slots is not None:return
        p['equipment_slots']=None
        if p.get('equipment_presence') is None:p['equipment_presence']={}
        for item,present in value.items():
            if present and item not in p['slots'].values() and item not in p['residuals']:
                self._retain_item(player,item,include_empty=True,include_temporary=True)
            p['equipment_presence'][item]=present

    def _sources(self,player):
        p=self._player(player);sources={}
        if p['dead']:return sources
        for item in set(p['slots'].values()):
            if p.get('equipment_presence') is not None and p['equipment_presence'].get(item) is not True:continue
            w=self.state['weapons'][item]
            if w['affix']:sources[item]=dict(affix=w['affix'],quality=w['quality'],affix_quality=w['affix_quality'],fields=self._raw(p,item,w),held=True)
        for item,r in p['residuals'].items():
            if item not in sources:
                w=self.state['weapons'].get(item)
                if w and w['owner']==player and p.get('equipment_presence') is not None and p['equipment_presence'].get(item) is not True:continue
                if self.per_item_growth:
                    if not w or w['owner']!=player or not w['affix']:continue
                    sources[item]=dict(affix=w['affix'],quality=w['quality'],affix_quality=w['affix_quality'],fields=self._raw(p,item,w),held=False)
                    continue
                if w and self.descriptors[str(w['affix']['archetype'])].get('temporary'):
                    if w['owner']!=player:continue
                    sources[item]=dict(affix=w['affix'],quality=w['quality'],affix_quality=w['affix_quality'],fields=self._raw(p,item,w),held=False)
                else:sources[item]=r|{'held':False}
        return sources

    def _specials(self,player):
        result={}
        for item,s in self._sources(player).items():
            special=s['affix']['special']
            if special:result.setdefault(special['key'],[]).append((item,special))
        return result

    def _furnace_respawn(self,event,p,data,resources):
        # Match a native full-health respawn and the later reapplication of
        # the same carried Furnace bonus. Ordinary pickups never arm this.
        pending=p.get('furnace_respawn')
        hp=resources.get('hp')
        maximum=resources.get('max_hp')
        epoch=data.get('actor_epoch')
        slots=data.get('equipment_slots')
        if (not self.per_item_growth or type(epoch) is not int or
            type(hp) is not int or type(maximum) is not int or maximum<=0 or
            not isinstance(slots,list) or len(slots)!=6):
            p.pop('furnace_respawn',None)
            return
        if hp and not pending:return
        rates={}
        for item in slots:
            weapon=self.state['weapons'].get(item)
            if (weapon and weapon.get('owner')==event['player'] and weapon.get('affix')
                and weapon['affix']['archetype']==0):
                rate=self._raw(p,item,weapon).get('maxHpRate',1)
                if rate>1:rates[item]=rate
        if hp==0 and rates:
            p['furnace_respawn']=dict(death_epoch=epoch,rates=rates)
            return
        p.pop('furnace_respawn',None)
        if not pending or hp<=0 or rates!=pending['rates']:return
        if 'base' not in pending:
            if epoch>pending['death_epoch'] and hp==maximum:
                pending.update(base=hp,epoch=epoch,start=event['time_ms'])
                p['furnace_respawn']=pending
            return
        base=pending['base']
        # Restore only while the same full respawn baseline and Furnace sources persist.
        if epoch!=pending['epoch'] or hp!=base or event['time_ms']<pending['start']:return
        if maximum==base:
            p['furnace_respawn']=pending
            return
        expected=base*math.prod(rates.values())
        if maximum>base and abs(maximum-expected)<=1:
            self._action(event,event['player'],'furnace_respawn','resource.delta',
                         dict(resource='hp',expected_current=base,delta=maximum-base,target_balance=maximum))

    def _rune_opportunity_carried(self,player):
        p=self._player(player)
        if p['dead'] or p['equipment_slots'] is None:return False
        for item in p['equipment_slots']:
            weapon=self.state['weapons'].get(item)
            affix=weapon.get('affix') if weapon and weapon.get('owner')==player else None
            special=affix.get('special') if affix else None
            if special and special.get('key')=='rune_proc':return True
        return False

    def _authority(self,event,p):
        team=self.state['teams'][p['team']];authority=event.get('authority')
        members=[x for x in self.state['players'].values() if x['team']==p['team']]
        if len(members)>1 and not authority:raise ValueError('Shared team events need one authoritative source')
        if team['authority'] and authority!=team['authority']:raise ValueError('Conflicting team authority')
        if authority:team['authority']=authority
        return team

    def _action(self,event,player,key,kind,payload,**extra):
        p=self._player(player)
        self.actions.append(dict(event=event['id'],player=player,key=key,kind=kind,payload=payload,
             expected=self._expected(p)|{'event_time_ms':event['time_ms']},**extra))

    @staticmethod
    def _expected(p):
        result={'growth_epoch':p['epoch']}
        if p['actor_epoch'] is not None:result['actor_epoch']=p['actor_epoch']
        if p['binding_epoch'] is not None:result['binding_epoch']=p['binding_epoch']
        return result

    @staticmethod
    def _action_scope_current(expected,p):
        if expected.get('growth_epoch')!=p['epoch']:return False
        return all(expected.get(key) is None or p.get(key) is None or expected[key]==p[key]
                   for key in ('actor_epoch','binding_epoch'))

    @staticmethod
    def _clear_backlash_observation(p):
        for key in p.get('backlash_observed',{}):p['backlash'].pop(key,None)
        p.pop('backlash_observed',None)
        p.pop('backlash_scope',None)

    @staticmethod
    def _invalidate_item_actor_observations(p):
        """A proven new binding must supply its own equipment and actor facts."""
        p['slots']={};p['equipment_slots']=None;p['residuals']={}
        p.pop('equipment_presence',None);p.pop('native_growth_equipment',None)
        p['resources'].update(hp=None,max_hp=None,fp=None,max_fp=None)
        p['actual_attributes']=None;p['attributes_without_nightembers']=None

    def _backlash_observation(self,event,p,data):
        groups=data['groups'];keys=('poison_rot','bleed_frost','sleep_madness')
        if not isinstance(groups,dict) or set(groups)!=set(keys):raise ValueError('Complete backlash observation required')
        scope=[data['actor_epoch'],data['binding_epoch']]
        if (any(type(value) is not int or value<0 for value in scope) or
            p.get('backlash_scope')!=scope or p['actor_epoch']!=scope[0] or p['binding_epoch']!=scope[1] or
            event.get('actor_epoch',scope[0])!=scope[0]):
            raise ValueError('Backlash observation requires the current resource binding')
        duration=int(self.config['darknightSpecialCosts']['nearbyAilmentBacklash']['durationSeconds']*1000)
        for value in groups.values():
            if value is None or type(value) is int and value==0:continue
            if (not isinstance(value,dict) or set(value)!={'generation','expires_at_ms'} or
                type(value['generation']) is not int or value['generation']<=0 or
                type(value['expires_at_ms']) is not int or value['expires_at_ms']<0 or
                value['expires_at_ms']>event['time_ms']+duration):
                raise ValueError('Invalid backlash observation')
        observed=p.setdefault('backlash_observed',{})
        for key,value in groups.items():
            prior=observed.get(key)
            if value is None:
                p['backlash'].pop(key,None)
                if prior:prior['active']=False
                continue
            if value==0:
                p['backlash'].pop(key,None)
                if prior:prior.update(active=False,closed=True)
                continue
            generation=value['generation'];expiry=value['expires_at_ms']
            if prior and (generation<prior['generation'] or generation==prior['generation'] and prior['closed']):
                raise ValueError('Backlash generation is stale or closed')
            if prior and generation==prior['generation']:expiry=min(expiry,prior['expires_at_ms'])
            current=dict(generation=generation,expires_at_ms=expiry,active=expiry>event['time_ms'],closed=False)
            observed[key]=current
            if current['active']:p['backlash'][key]=expiry
            else:p['backlash'].pop(key,None)

    def _rune_opportunity(self,event,p,data):
        policy=self.config['darknightSpecialCosts']['attackRuneLoss'].get('opportunityPolicy')
        if canonical(policy)!=canonical(RUNE_OPPORTUNITY_POLICY):raise ValueError('Rune opportunity policy unavailable')
        ident=data.get('opportunity_id');balance=data.get('balance')
        scope=[data.get('actor_epoch'),data.get('binding_epoch')]
        if not self._valid_native_trigger(ident) or type(balance) is not int or balance<0:
            raise ValueError('Verified attack opportunity identity and balance required')
        if any(type(value) is not int or value<0 for value in scope) or event.get('actor_epoch',scope[0])!=scope[0]:
            raise ValueError('Verified attack opportunity scope required')
        request=dict(player=event['player'],time_ms=event['time_ms'],actor_epoch=scope[0],binding_epoch=scope[1],balance=balance)
        fingerprint=canonical(request);seen=self.state.setdefault('rune_opportunity_seen',{})
        if ident in seen:
            if seen[ident]!=fingerprint:raise ValueError('Conflicting rune opportunity')
            return
        clock=p.get('rune_opportunity_clock')
        if not clock or not clock['ready'] or clock['scope']!=scope or p['actor_epoch']!=scope[0] or p['binding_epoch']!=scope[1]:
            raise ValueError('Rune opportunity requires current complete equipment binding')
        seen[ident]=fingerprint
        def decide():
            latest=self.db.execute('''SELECT MAX(time_ms) FROM core_events WHERE run=? AND ordinal<
                (SELECT ordinal FROM core_events WHERE run=? AND event=?)''',
                (self.run,self.run,event['id'])).fetchone()[0]
            if latest is not None and event['time_ms']<latest:return dict(status='late',attempt=False)
            anchor=clock['anchor']
            if anchor is None or not self._rune_opportunity_carried(event['player']):return dict(status='not-carried',attempt=False)
            if event['time_ms']-anchor<=policy['cooldownThresholdMs']:return dict(status='cooldown',attempt=False)
            roll=self.randbelow(policy['chanceDenominator'])+1
            return dict(status='attempt',attempt=True,roll=roll,success=roll<=policy['chanceNumerator'])
        result=self._decision('rune-opportunity:'+ident,request,decide)
        if result['attempt']:
            clock['anchor']=event['time_ms']
            rule=self.config['darknightSpecialCosts']['attackRuneLoss']
            if result['success'] and balance>=rule['minimumBalance']:
                self._action(event,event['player'],'rune_proc','resource.delta',dict(resource='runes',delta=-rule['deduct'],
                    expected_current=balance,target_balance=balance-rule['deduct'],opportunity_id=ident))

    def _parry_resolved(self,event,p,data):
        player=event['player'];kind=PARRY_EVENT
        resolution=classify_parry(data)
        seen=self.state['parry_seen'];key=data.get('parry_id')
        fact=dict(player=player,success=data.get('success'),source_kind=data.get('source_kind'),
                  source_item=data.get('source_item'),resolution_kind=data.get('resolution_kind'))
        scoped=event['origin']=='game' or any(k in data for k in ('held_slots','binding_epoch'))
        if scoped:
            fact['growth_basis']=dict(time_ms=event['time_ms'],actor_epoch=data.get('actor_epoch'),
                binding_epoch=data.get('binding_epoch'),held_slots=data.get('held_slots'))
        fingerprint=canonical(fact)
        if isinstance(key,str) and key in seen:
            if seen[key]!=fingerprint:raise ValueError('Conflicting verified parry resolution; refusing another credit')
        if resolution['verified']:
            source=resolution['source_item']
            key=resolution['event_key']
            if key in seen:
                if seen[key]!=fingerprint:raise ValueError('Conflicting verified parry resolution; refusing another credit')
            else:
                # Reserve the verified run-wide ID even if item evidence is
                # still pending, so another player cannot claim it meanwhile.
                seen[key]=fingerprint
                if resolution['eligible'] and source not in self.state['weapons']:
                    raise Dependency('Verified parry source item identity is not yet available')
                growth_player=p
                equipment_matches=True
                if scoped:
                    proof=p.get('native_growth_equipment');hands=data.get('held_slots')
                    scope=[data.get('actor_epoch'),data.get('binding_epoch')]
                    equipment_matches=(all(type(v)is int and v>=0 for v in scope) and
                        isinstance(hands,dict) and set(hands)=={'left','right'} and proof is not None and
                        proof['time_ms']==event['time_ms'] and proof['scope']==scope and
                        proof['held_slots']==hands and p['actor_epoch']==scope[0] and p['binding_epoch']==scope[1] and
                        p['equipment_slots']==proof['equipment_slots'] and
                        {hand:p['slots'].get(hand) for hand in ('left','right')}==hands)
                    hand_proof=p.get('native_parry_hands')
                    if hand_proof and hand_proof==dict(time=event['time_ms'],scope=scope,hands=hands) and scope==[p['actor_epoch'],p['binding_epoch']]:
                        held={hand:item for hand,item in hands.items() if item is not None}
                        equipment_matches=all(self.state['weapons'].get(item,{}).get('owner')==player for item in held.values())
                        growth_player=dict(p,slots=held)
                if (equipment_matches and resolution['eligible'] and source in growth_player['slots'].values()
                        and self.state['weapons'][source]['owner']==player):
                    credit_held_growth(growth_player,self.state['weapons'],self.descriptors,kind,per_item=self.per_item_growth)

    def _native_growth_trigger(self,event,p,data):
        ident=data['trigger_id'];source=data['source_id'];scope=[data['actor_epoch'],data['binding_epoch']]
        match=re.fullmatch(r'native-state199:([0-9]+):([0-9]+)',source) if isinstance(source,str) else None
        if (not match or not isinstance(ident,str) or
            not re.fullmatch(r'growth-trigger:native:'+re.escape(match.group(1))+':'+re.escape(match.group(2))+r':[0-9]+',ident) or
            data['source_kind']!='native_state199_successor' or not self._valid_native_trigger(ident)):
            raise ValueError('Invalid native growth trigger identity')
        if any(type(x) is not int or x<0 for x in scope) or event.get('actor_epoch',scope[0])!=scope[0]:
            raise ValueError('Invalid native growth trigger scope')
        hands=data['held_slots']
        if not isinstance(hands,dict) or set(hands)!={'left','right'} or any(x is not None and (not isinstance(x,str) or not x) for x in hands.values()):
            raise ValueError('Both event-time held slots required')
        request=dict(player=event['player'],source_kind=data['source_kind'],source_id=source,
                     actor_epoch=scope[0],binding_epoch=scope[1],time_ms=event['time_ms'],held_slots=hands)
        fingerprint=canonical(request);seen=self.state.setdefault('native_growth_seen',{})
        identity=canonical([event['player'],ident])
        self.state['native_growth_scope_version']=2
        if identity in seen:
            if seen[identity]!=fingerprint:raise ValueError('Conflicting native growth trigger')
            return
        seen[identity]=fingerprint
        proof=p.get('native_growth_equipment')
        def decide():
            valid=(not p['dead'] and proof is not None and proof['time_ms']==event['time_ms'] and
                   proof['scope']==scope and proof['held_slots']==hands and
                   p['actor_epoch']==scope[0] and p['binding_epoch']==scope[1] and
                   p['equipment_slots']==proof['equipment_slots'] and
                   {hand:p['slots'].get(hand) for hand in ('left','right')}==hands)
            if self.per_item_growth:
                partial=p.get('partial_kill_equipment') or {}
                if valid:items=proof['equipment_slots']
                elif (not p['dead'] and partial.get('growth_receipt')==ident and partial['time']==event['time_ms'] and
                      partial['epoch']==p['actor_epoch']==scope[0] and partial['binding_epoch']==p['binding_epoch']==scope[1]):
                    items=partial['items']
                else:return dict(items=[])
                return dict(items=sorted({item for item in items if item is not None and
                    self.state['weapons'][item]['affix'] is not None and
                    growth_event(self.descriptors[str(self.state['weapons'][item]['affix']['archetype'])])=='enemy.defeated'}))
            if not valid:return dict(families=[])
            families={str(self.state['weapons'][item]['affix']['archetype']) for item in hands.values()
                      if item is not None and self.state['weapons'][item]['affix'] is not None}
            return dict(families=sorted(f for f in families if growth_event(self.descriptors[f])=='enemy.defeated'))
        key='native-growth:'+identity
        legacy='native-growth:'+ident
        saved=self.db.execute('SELECT request FROM core_decisions WHERE run=? AND key=?',(self.run,legacy)).fetchone()
        if saved and json.loads(saved['request']).get('player')==event['player']:key=legacy
        result=self._decision(key,request,decide)
        if self.per_item_growth:
            for item in result['items']:
                if item not in self.state['weapons']:raise Dependency('Saved native growth item identity not yet available')
                w=self.state['weapons'][item];w['growth']=w.get('growth',0)+1
        else:
            for family in result['families']:p['kills'][family]=p['kills'].get(family,0)+1

    def _reduce(self,event):
        kind=event['type'];data=event['payload'];player=event['player']
        if kind=='session.start':
            profile=data.get('profile')
            if profile not in self.config['delivery']['profiles']:raise ValueError('Unknown delivery profile')
            if self.state['started'] and self.state['profile']!=profile:raise ValueError('Run profile cannot change')
            if self.state['origin'] and self.state['origin']!=event['origin']:raise ValueError('Game and replay runs must use separate databases/run IDs')
            self.state.update(started=True,profile=profile,origin=event['origin'])
            for member in data.get('players',[player]):
                mid=member['id'] if isinstance(member,dict) else member
                if not isinstance(mid,str) or not mid:raise ValueError('Stable player IDs required')
                self._player(mid,member.get('team',event.get('team')) if isinstance(member,dict) else event.get('team'))
            reporter=self._player(player,event.get('team'))
            if 'actor_epoch' in data:
                if data['actor_epoch'] is not None and reporter['actor_epoch']!=data['actor_epoch']:
                    if self.per_item_growth:self._invalidate_item_actor_observations(reporter)
                    self._clear_backlash_observation(reporter);reporter.pop('rune_opportunity_clock',None)
                if data['actor_epoch'] is not None and reporter['actor_epoch']!=data['actor_epoch']:reporter['combo']=None
                reporter['actor_epoch']=data['actor_epoch']
            return
        if not self.state['started']:raise Dependency('session.start required')
        if self.state['origin']!=event['origin']:raise ValueError('Cannot mix game and replay events in one run')
        if self.state['ended']:
            if kind=='session.end':return
            raise ValueError('Run has ended; use a new run ID')
        p=self._player(player,event.get('team'))
        actor_epoch=event.get('actor_epoch',data.get('actor_epoch'))
        if kind=='backlash.observed':
            self._backlash_observation(event,p,data)
            return
        if kind=='attack.rune_opportunity':
            self._rune_opportunity(event,p,data)
            return
        if kind==PARRY_EVENT:
            self._parry_resolved(event,p,data)
            return
        if kind=='growth.native_trigger':
            self._native_growth_trigger(event,p,data)
            return
        if kind in ('weapon.equipped','weapon.dropped','weapon.transferred','player.died'):
            p.pop('native_growth_equipment',None)
            p.pop('native_parry_hands',None)
        if actor_epoch is not None and (type(actor_epoch) is not int or actor_epoch<0):
            raise ValueError('Invalid observed actor epoch')
        binding=data.get('binding_epoch') if kind=='resource.changed' else None
        if self.per_item_growth and ((actor_epoch is not None and p['actor_epoch']!=actor_epoch) or
                                     (binding is not None and p['binding_epoch']!=binding)):
            self._invalidate_item_actor_observations(p)
        if actor_epoch is not None:
            if p['actor_epoch']!=actor_epoch:
                self._clear_backlash_observation(p)
                p.pop('rune_opportunity_clock',None)
            if p['combo'] and p['actor_epoch']!=actor_epoch:p['combo']=None
            p['actor_epoch']=actor_epoch
        if kind=='tick' and self.per_item_growth:
            for transfer in data.get('invite_item_handoffs',[]):
                w=self.state['weapons'].get(transfer['item'])
                if not w or not w.get('affix') or w.get('pickup_event')!=transfer['pickup_event']:continue
                if w.get('owner')!=player and (w.get('owner') is not None or w.get('dropped_by')!=player):continue
                receipts=w.setdefault('received_handoffs',{})
                key=transfer['receipt'];creation=str(transfer['creation'])
                previous=receipts.get(creation)
                if previous and previous['receipt']!=key:continue
                # A late packet can include growth learned after the next drop.
                # Only the increase above the last accepted balance is new.
                baseline=w.get('pickup_base_growth',0)
                paid=previous['paid'] if previous else 0
                delta=max(0,transfer['count']-baseline-paid)
                w['growth']=w.get('growth',0)+delta
                w['pickup_inherited']=w.get('pickup_inherited',0)+delta
                floor=w.setdefault('growth_floor',{})
                directions=self.descriptors[str(w['affix']['archetype'])]['fields']
                for field,value in transfer['floor'].items():
                    if field in directions:
                        choose=min if directions[field]<0 else max
                        floor[field]=choose(floor.get(field,value),value)
                receipts[creation]=dict(receipt=key,paid=paid+delta,count=max(previous['count'] if previous else 0,transfer['count']))
        if kind=='tick' and 'invite_rescue_expiries_ms' in data:
            ends=data['invite_rescue_expiries_ms']
            if not isinstance(ends,list) or len(ends)>9 or any(type(t)!=int or t<0 or t>event['time_ms']+32000 for t in ends):
                raise ValueError('Invalid invite rescue expiry')
            p['invite_rescue_expiries_ms']=ends
        if kind=='session.end':
            self.state['ended']=True
            for member in self.state['players'].values():member.update(dead=True,slots={},residuals={})
        elif kind=='weapon.generated':
            item=event.get('item')
            if not isinstance(item,str) or not item:raise ValueError('Stable item ID required')
            q=quality(data['quality']);caps=data['capabilities'];capability_set(caps)
            request=dict(definition=data['definition'],quality=q,capabilities=caps,source=data['source'])
            if type(data.get('starter',False)) is not bool:raise ValueError('Starter observation must be boolean')
            request['starter']=data.get('starter',False)
            if self.db.execute('SELECT 1 FROM core_decisions WHERE run=? AND key=?',(self.run,'imported:'+item)).fetchone():
                raise ValueError('Item already has an imported draw; generation must not roll again')
            def draw():
                source=data['source'];rule=self.config['formalDistribution']
                starter=source=='starter' or data.get('starter') is True
                reward_kind={'blue':'twilight','purple':'darknight'}.get(('white','blue','purple','gold')[q])
                if source=='reward-companion':
                    if q!=2 or starter:raise ValueError('Upgrade companions must be ordinary purple equipment')
                    return None
                if source=='reward-armament':
                    if reward_kind is None or starter:raise ValueError('Reward armaments require blue or purple equipment')
                elif not starter and source not in rule['sources']:raise ValueError('Unrecognized formal weapon source')
                if starter:return None
                if source!='reward-armament' and self.randbelow(100)>=rule['appearancePercent']:return None
                eligible=eligible_archetypes(self.config,caps)
                if not eligible:raise ValueError('No eligible archetypes; generation cannot omit a configured branch')
                i=eligible[self.randbelow(len(eligible))]
                return self._affix(i,reward_kind if source=='reward-armament' else draw_kind(self.config,q,randbelow=self.randbelow),q,caps)
            affix=self._decision('generated:'+item,request,draw)
            if item not in self.state['weapons']:
                self.state['weapons'][item]=dict(definition=data['definition'],quality=q,capabilities=caps,
                    affix=affix,affix_quality=min(q,2) if affix is not None else None,owner=None,generation=request)
        elif kind=='weapon.acquired':
            item=event.get('item');q=quality(data['quality']);capability_set(data['capabilities'])
            if not item:raise ValueError('Stable item ID required')
            if item not in self.state['weapons']:
                if 'affix' not in data:raise Dependency('Unregistered pickup must wait for generation or a complete verified affix import')
                if data['affix'] is None:
                    tier=None
                    if data.get('affix_quality') is not None:raise ValueError('No affix exists for the supplied affix quality')
                elif 'affix_quality' in data and data['affix_quality'] is not None:
                    tier=affix_quality(data['affix_quality'])
                elif event['origin']=='replay':
                    tier=min(q,2) # Legacy synthetic replay initialization, never native evidence.
                else:
                    raise ValueError('Verified affix_quality required for native affix import')
                if tier is not None and tier>min(q,2):raise ValueError('Affix quality exceeds weapon quality')
                request=dict(definition=data['definition'],quality=q,capabilities=data['capabilities'],affix=data['affix'],affix_quality=tier)
                imported=self._decision('imported:'+item,request,
                    lambda:None if data['affix'] is None else self._validate_import(data['affix'],tier,data['capabilities']))
                self.state['weapons'][item]=dict(definition=data['definition'],quality=q,
                    capabilities=data['capabilities'],affix=imported,affix_quality=tier,owner=None,generation=None)
            _,w=self._weapon(event)
            if w['quality']>q:return # Stale pickup cannot undo an upgrade or a later transfer.
            if w['quality']<q:raise Dependency('Pickup is ahead of the known weapon upgrade')
            if w['definition'] is not None and w['definition']!=data['definition']:raise ValueError('Pickup identity/quality mismatch')
            if 'affix_quality' in data and data['affix_quality'] is not None:
                tier=affix_quality(data['affix_quality'])
                if tier!=w['affix_quality']:raise ValueError('Pickup affix quality conflicts with the saved draw')
            if 'affix' in data:
                observed=None if data['affix'] is None else self._validate_import(data['affix'],w['affix_quality'],data['capabilities'])
                if observed!=w['affix']:raise ValueError('Pickup affix conflicts with the saved draw')
            w['definition']=data['definition']
            if w['capabilities']!=data['capabilities']:raise ValueError('Pickup cannot change fixed weapon capability identity')
            if w['owner'] and w['owner']!=player:raise ValueError('Pickup cannot change owner without a verified transfer')
            if self.per_item_growth and w['owner'] is None and w.get('dropped_by') not in (None,player):
                raise ValueError('Cross-player pickup requires a verified transfer')
            if w.get('owner')!=player:
                w.update(pickup_base_growth=w.get('growth',0),pickup_event=event['id'],pickup_inherited=0)
            w['owner']=player
            if self.per_item_growth:w.pop('dropped_by',None)
        elif kind=='weapon.equipped':
            item,w=self._weapon(event)
            if w['owner']!=player:raise Dependency('Item must be acquired by this player before equip')
            if type(data.get('held')) is not bool:raise ValueError('Held-hands observation required')
            hand=data.get('hand')
            if hand not in ('left','right'):raise ValueError('Only active left/right hands are growth sources')
            if data['held']:
                prior=p['slots'].get(hand)
                if prior and prior!=item:self._unset_hand(player,hand)
                p['slots'][hand]=item;p['residuals'].pop(item,None);p['dead']=False
                if p.get('equipment_presence') is not None:p['equipment_presence'][item]=True
                if p['equipment_slots'] is not None and item not in p['equipment_slots']:p['equipment_slots']=None
            elif p['slots'].get(hand)==item:self._unset_hand(player,hand)
        elif kind=='weapon.dropped':
            item,w=self._weapon(event)
            if w['owner'] not in (None,player):raise ValueError('Drop owner mismatch')
            self._unhold(player,item,retain_output=not self.per_item_growth)
            if self.per_item_growth:
                p['residuals'].pop(item,None)
                if p['equipment_slots'] is not None and item in p['equipment_slots']:p['equipment_slots']=None
                if p.get('equipment_presence') is not None:p['equipment_presence'].pop(item,None)
                if w['owner']==player:w['dropped_by']=player
            w['owner']=None
        elif kind=='weapon.transferred':
            item,w=self._weapon(event);source=data['from_player'];target=data['to_player']
            if w['owner']==target:return
            if self.per_item_growth and w['owner'] is None and w.get('dropped_by') is not None and w['dropped_by']!=source:
                raise ValueError('Transfer source conflicts with recorded dropper')
            if w['owner']!=source and not (self.per_item_growth and w['owner'] is None and w.get('dropped_by')==source):
                raise Dependency('Transfer source ownership not yet observed')
            self._player(target,event.get('team'));self._unhold(source,item,retain_output=not self.per_item_growth)
            if self.per_item_growth:
                previous=self._player(source);previous['residuals'].pop(item,None)
                if previous['equipment_slots'] is not None and item in previous['equipment_slots']:previous['equipment_slots']=None
                if previous.get('equipment_presence') is not None:previous['equipment_presence'].pop(item,None)
                w.pop('dropped_by',None)
            w['owner']=target
        elif kind=='weapon.upgraded':
            item,w=self._weapon(event);before,after=upgrade_transition(data['from_quality'],data['to_quality'],data.get('upgrade_route'))
            if w['quality']>=after:return # A stale quality observation must not roll an earlier step again.
            if w['quality']!=before:raise Dependency('Prior weapon quality not yet available')
            if w['owner']!=player:raise Dependency('Upgrade owner is not yet available')
            if w['affix'] is not None:
                a=w['affix'];fields=self._raw(p,item,w)
                request=dict(archetype=a['archetype'],kind=a['kind'],ordinary=a['ordinary'],
                             special=a['special'],from_quality=before,to_quality=after,
                             from_affix_quality=w['affix_quality'])
                upgraded=self._decision('upgrade:'+item+':'+str(after),request,
                    lambda:copy.deepcopy(a) if after==3 else self._affix(a['archetype'],
                       draw_kind(self.config,after,existing=a['kind'],randbelow=self.randbelow),after,w['capabilities'],a))
                if not self.descriptors[str(a['archetype'])].get('temporary'):
                    if self.per_item_growth:w['growth_floor']=fields
                    else:p['floors'][item]=fields
                w['affix']=upgraded
                if after<3:w['affix_quality']=after
            w['quality']=after
            w['definition']=data.get('definition') # Unknown current definition is not the old quality's ID.
            if ((p['equipment_slots'] is not None and item in p['equipment_slots'] or
                 p.get('equipment_presence') is not None and item in p['equipment_presence']) and item in p['residuals']):
                p['residuals'][item].update(affix=copy.deepcopy(w['affix']),quality=after,affix_quality=w['affix_quality'])
            # Upgrading in inventory must not grant growth to an old dropped output.
        elif kind=='enemy.defeated':
            enemy=data.get('enemy');eligible=data.get('eligible_players')
            if not isinstance(enemy,str) or not enemy or not isinstance(eligible,list):raise ValueError('Authoritative enemy identity and eligible player IDs required')
            for pid in set(eligible):
                member=self._player(pid);seen=enemy
                if seen in member['kill_seen'] or member['dead']:continue
                member['kill_seen'].append(seen)
                partial=member.get('partial_kill_equipment') or {}
                if member['equipment_slots'] is None and partial.get('time')==event['time_ms'] and partial.get('epoch')==member['actor_epoch']:
                    carried=[item for item in partial['items'] if self.state['weapons'][item]['owner']==pid]
                    member=dict(member,equipment_slots=carried)
                credit_held_growth(member,self.state['weapons'],self.descriptors,kind,per_item=self.per_item_growth)
        elif kind=='player.died':
            if not p['dead']:
                p['rescue_cost_items']=[item for item,_ in self._specials(player).get('team_rescue',[])]
            floors=p['floors'] if self.per_item_growth else {}
            p.update(epoch=p['epoch']+1,kills={},slots={},equipment_slots=None,residuals={},floors={},combo=None,
                     backlash={},dead=True,actual_attributes=None,attributes_without_nightembers=None)
            p['floors']=floors
            p.pop('equipment_presence',None)
            p.pop('backlash_observed',None);p.pop('backlash_scope',None)
        elif kind=='resource.changed':
            p.pop('native_parry_hands',None)
            if 'parry_hands' in data:
                hands=data['parry_hands'];scope=[actor_epoch,data.get('binding_epoch')]
                if (not isinstance(hands,dict) or set(hands)!={'left','right'} or
                    any(v is not None and not isinstance(v,str) for v in hands.values()) or
                    any(type(v)is not int or v<0 for v in scope)):
                    raise ValueError('Invalid native parry hands')
                p['native_parry_hands']=dict(time=event['time_ms'],scope=scope,hands=dict(hands))
            complete='equipment_slots' in data or 'held_slots' in data
            p.pop('native_growth_equipment',None)
            p.pop('partial_kill_equipment',None)
            if complete and 'equipment_presence' in data:
                slots=data.get('equipment_slots')
                if not isinstance(slots,list) or len(slots)!=6:raise ValueError('Six equipment slots required')
                self._equipment_presence(player,data['equipment_presence'],complete_slots=slots)
            if complete:self._equipment_snapshot(player,data)
            if not complete and 'equipment_presence' in data:
                self._equipment_presence(player,data['equipment_presence'])
                p['partial_kill_equipment'] = dict(time=event['time_ms'], epoch=p['actor_epoch'],
                    items=[item for item,present in data['equipment_presence'].items() if present])
                if 'growth_receipt' in data:
                    p['partial_kill_equipment'].update(growth_receipt=data['growth_receipt'],binding_epoch=data.get('binding_epoch'))
            observed_resources=resource_values(data.get('resources'))
            p['resources'].update(observed_resources)
            if 'actual_attributes' in data:p['actual_attributes']=copy.deepcopy(data['actual_attributes'])
            if 'attributes_without_nightembers' in data:p['attributes_without_nightembers']=baseline_attributes(data['attributes_without_nightembers'])
            if 'binding_epoch' in data:
                if data['binding_epoch'] is not None and p['binding_epoch']!=data['binding_epoch']:
                    self._clear_backlash_observation(p)
                    p.pop('rune_opportunity_clock',None)
                if data['binding_epoch'] is not None and p['binding_epoch']!=data['binding_epoch']:p['combo']=None
                p['binding_epoch']=data['binding_epoch']
            self._furnace_respawn(event,p,data,observed_resources)
            if complete and type(actor_epoch) is int and actor_epoch>=0 and type(data.get('binding_epoch')) is int and data['binding_epoch']>=0:
                p['native_growth_equipment']=dict(time_ms=event['time_ms'],scope=[actor_epoch,data['binding_epoch']],
                    held_slots=copy.deepcopy(data['held_slots']),equipment_slots=list(data['equipment_slots']))
            if actor_epoch is not None and data.get('binding_epoch') is not None:
                p['backlash_scope']=[actor_epoch,data['binding_epoch']]
                if complete:
                    scope=[actor_epoch,data['binding_epoch']];clock=p.get('rune_opportunity_clock')
                    carried=self._rune_opportunity_carried(player)
                    if not clock or clock['scope']!=scope:clock={'scope':scope,'anchor':None,'ready':False}
                    if not carried:clock['anchor']=None
                    elif clock['anchor'] is None:clock['anchor']=event['time_ms']
                    clock['ready']=True;p['rune_opportunity_clock']=clock
            if (complete or 'equipment_presence' in data) and not (complete and actor_epoch is not None and data.get('binding_epoch') is not None):
                if p.get('rune_opportunity_clock') is not None:p['rune_opportunity_clock']['ready']=False
        elif kind=='combo.changed':
            if 'stage' not in data:raise ValueError('Native combo stage observation required')
            stage=data['stage']
            if stage is not None and (type(stage) is not int or not 0<=stage<=3):
                raise ValueError('Native combo stage must be null or 0..3 (zero means chain ended)')
            p['combo']=stage
        elif kind=='grace.counter':
            team=self._authority(event,p);count=data.get('team_opened')
            if type(count) is not int or not 0<=count<=0x7fffffff:raise ValueError('Native team opened count required')
            team['native_grace_count']=max(team.get('native_grace_count',0),count)
            team['grace_history_known']=True
        elif kind=='grace.snapshot':
            team=self._authority(event,p);ids=data.get('distinct_grace_ids')
            if not isinstance(ids,list) or any(not isinstance(x,str) or not x for x in ids):raise ValueError('Stable distinct grace IDs required')
            team['graces']=sorted(set(team['graces'])|set(ids))
            team['grace_history_known']=True
        elif kind=='player.rescued':
            rescued=data.get('rescued_player');rescue_id=data.get('rescue_id')
            if not rescue_id or rescued not in self.state['players']:raise Dependency('Rescued player and stable rescue identity required')
            recipient=self._player(rescued);team=self._authority(event,recipient)
            if event.get('team') and event['team']!=recipient['team']:raise ValueError('Rescue recipient belongs to another team')
            r=RescuePenalty(self.config);r.expiries=team['rescue_expiries'];r.seen=set(team['rescue_seen'])
            has_penalty='team_rescue' in self._specials(rescued)
            if recipient['dead']:
                has_penalty=any(self.state['weapons'].get(item,{}).get('owner')==rescued
                                for item in recipient.get('rescue_cost_items',[]))
            r.rescued(rescue_id,rescued,event['time_ms']/1000,has_penalty=has_penalty)
            team.update(rescue_expiries=r.expiries,rescue_seen=sorted(r.seen))
        elif kind=='flask.used':
            if type(data.get('healing_flask')) is not bool:raise ValueError('Healing flask event must be confirmed')
            if data['healing_flask']:
                specials=self._specials(player);resources=resource_values(data.get('resources',{}))
                if 'flask_fp' in specials:
                    fp=resources.get('fp')
                    if type(fp) is not int and event['origin']=='game':pass
                    else:
                        if type(fp) is not int or fp<0:raise ValueError('Current FP observation required')
                        rule=self.config['darknightSpecialCosts']['flaskFpLoss']
                        # Events archived before the balance change keep their original debit on replay.
                        if data.get('fp_cost_basis')=='current_percent':
                            debit=fp*rule['currentFpPercent']//100
                        else:
                            debit=min(fp,rule['deductPoints'])
                        if debit:self._action(event,player,'flask_fp','resource.delta',dict(resource='fp',delta=-debit,expected_current=fp,target_balance=fp-debit))
                pairs={tuple(s['pair']) for _,s in specials.get('flask_pair',[])}
                # Same named cost never gains weight from the number of fields.
                increments={};ailments=data.get('ailments',{})
                if not isinstance(ailments,dict):raise ValueError('Ailment observations must be an object')
                has_immunity='immune' in ailments or any(isinstance(v,dict) and 'immune' in v for v in ailments.values())
                if 'thresholds' not in ailments:
                    if any(not isinstance(v,dict) for v in ailments.values()):raise ValueError('Ailment observations must be objects')
                    ailments=dict(thresholds={k:v.get('threshold') for k,v in ailments.items()},
                                  active={k:v.get('active') for k,v in ailments.items()},
                                  immune={k:v.get('immune') for k,v in ailments.items()})
                if any(not isinstance(ailments.get(k,{}),dict) for k in ('thresholds','active','immune')):
                    raise ValueError('Ailment observation maps must be objects')
                # Old replay fixtures predate immunity evidence. Game events
                # require explicit facts and never turn unknown into false.
                immunity=ailments.get('immune',{}) if event['origin']=='game' or has_immunity else None
                for pair in sorted(pairs):
                    result=on_flask(pair,ailments.get('thresholds',{}),ailments.get('active',{}),
                        event_id=event['id'],healing_flask_event=True,
                        fraction=self.config['darknightSpecialCosts']['flaskAilments']['thresholdFraction'],
                        immune=immunity,allow_unknown=event['origin']=='game')
                    for name,value in result['increments'].items():increments[name]=max(increments.get(name,0),value)
                for name,value in increments.items():
                    self._action(event,player,'flask_pair:'+name,'ailment.add',dict(ailment=name,amount=value,
                        expected_threshold=ailments['thresholds'][name],skip_active=True,expected_active=False,refresh_active_duration=False,
                        **({'expected_immune':False} if event['origin']=='game' else {})))
        elif kind=='attack.native_proc':
            trigger=data.get('native_trigger');success=data.get('native_success');balance=data.get('balance')
            if not self._valid_native_trigger(trigger) or type(success) is not bool:raise ValueError('Confirmed native probability result and stable trigger required')
            if type(balance) is not int or balance<0:raise ValueError('Actual rune balance required')
            fingerprint=canonical(dict(player=player,native_success=success,balance=balance));seen=self.state['native_proc_seen']
            if trigger in seen:
                if seen[trigger]!=fingerprint:raise ValueError('Conflicting native probability trigger')
            else:
                seen[trigger]=fingerprint
                rule=self.config['darknightSpecialCosts']['attackRuneLoss']
                if 'rune_proc' in self._specials(player) and success and balance>=rule['minimumBalance']:
                    self._action(event,player,'rune_proc','resource.delta',dict(resource='runes',delta=-rule['deduct'],
                        expected_current=balance,target_balance=balance-rule['deduct'],native_trigger=trigger))
        elif kind=='ailment.triggered':
            if type(data.get('in_native_radius')) is not bool or not data.get('subject'):raise ValueError('Native radius/subject observation required')
            rule=self.config['darknightSpecialCosts']['nearbyAilmentBacklash']
            for key,pair in zip(('poison_rot','bleed_frost','sleep_madness'),rule['pairs']):
                if data['in_native_radius'] and data.get('ailment') in pair and key in self._specials(player):
                    p['backlash'][key]=event['time_ms']+int(rule['durationSeconds']*1000)
        elif kind!='tick':raise ValueError('Unhandled contract event: '+kind)
        if kind.startswith('weapon.') and event.get('item') in self.state['weapons']:
            if p.get('rune_opportunity_clock') is not None:p['rune_opportunity_clock']['ready']=False
            revision=event.get('item_revision',data.get('item_revision'))
            if revision is not None:
                if type(revision) is not int or revision<0:raise ValueError('Invalid observed item revision')
                w=self.state['weapons'][event['item']]
                w['item_revision']=max(w.get('item_revision',0),revision)

    def _desired(self,player):
        p=self._player(player);desired={};families={};ordinary={};attributes={};specials=self._specials(player);chance_remaining={}
        now=self.state['now_ms']
        sources=self._sources(player)
        for item,source in (sorted(sources.items()) if self.per_item_growth else sources.items()):
            a=source['affix'];family=str(a['archetype']);d=self.descriptors[family];fields=source['fields']
            entry=families.setdefault(family,dict(fields={},filters=d['filters'],sources=[],condition=d.get('condition'),active=True))
            entry['sources'].append(item)
            for key,value in fields.items():
                if self.per_item_growth and family=='28' and key=='randomChanceValue':
                    chance_remaining[family]=chance_remaining.get(family,1.0)*(1-value/100)
                    continue
                if self.per_item_growth and key.endswith('DamageCutRate'):value=max(2**-126,value)
                prior=entry['fields'].get(key)
                if self.per_item_growth and prior is not None:
                    if family=='28':continue
                    if key in ATTRIBUTES:entry['fields'][key]=prior+value;continue
                    if key.endswith('Rate'):
                        entry['fields'][key]=max(2**-126,prior*value) if key.endswith('DamageCutRate') else prior*value;continue
                entry['fields'][key]=(min if d['fields'][key]<0 else max)(value if prior is None else prior,value)
            n=a['ordinary']
            if n:
                category='attribute_pair' if n['key'].startswith('attribute_pair:') else n['key']
                dest=ordinary.setdefault(category,dict(fields={},filters={},sources=[],twilight=[]));dest['sources'].append(item)
                if a['kind']=='twilight':
                    dest['twilight'].append(n['fields'])
                    continue
                for key,value in n['fields'].items():
                    stronger=max if key.endswith('ConsumptionRate') or key.endswith('DamageCutRate') else min
                    dest['fields'][key]=stronger(dest['fields'].get(key,value),value)
        for family,remaining in chance_remaining.items():
            families[family]['fields']['randomChanceValue']=min(99,math.floor(100*(1-remaining)+1e-8))
        for family,entry in families.items():
            condition=entry['condition']
            if condition:
                r=p['resources'];hp=r.get('hp');maximum=r.get('max_hp')
                entry['active']=None if hp is None or maximum is None or maximum<=0 else hp/maximum<=condition['hpRatioLte']
            raw=entry['fields'];fields=raw if entry['active'] is True else {}
            for key,value in fields.items():
                if key in ATTRIBUTES:attributes[key]=attributes.get(key,0)+value
            fields={key:value for key,value in fields.items() if key not in ATTRIBUTES}
            if fields:desired['positive:'+family]=dict(logical_key='positive:'+family,fields=fields,filters=entry['filters'],sources=sorted(entry['sources']))
            elif entry['active'] is None and raw:
                desired['positive:'+family]=dict(logical_key='positive:'+family,fields=raw,filters=entry['filters'],
                                                sources=sorted(entry['sources']),requires=['hp_current_and_maximum'])
        for category,entry in ordinary.items():
            # Start with the existing darknight cost, then charge each twilight weapon.
            for penalty in entry['twilight']:
                for key,value in penalty.items():
                    fields=entry['fields']
                    if key.endswith('Rate'):
                        fields[key]=fields.get(key,1)*value
                    else:
                        fields[key]=fields.get(key,0)+value
            for key,value in entry['fields'].items():
                if key in ATTRIBUTES:attributes[key]=attributes.get(key,0)+value
            fields={key:value for key,value in entry['fields'].items() if key not in ATTRIBUTES}
            if fields:desired['ordinary:'+category]=dict(logical_key='ordinary:'+category,fields=fields,filters={},sources=sorted(entry['sources']))
        if attributes:
            base=p['attributes_without_nightembers']
            cap=self.config['darknight']['boundaries']['finalAttribute']
            # Native SpEffect status fields are signed additions, not absolute stats.
            fields={key:max(1-cap,min(cap-1,value)) for key,value in attributes.items()}
            final=None
            if base is not None:
                final={key:min(self.config['darknight']['boundaries']['finalAttribute'],max(1,base[key]+attributes.get(key,0))) for key in ATTRIBUTES}
                fields={key:final[key]-base[key] for key in attributes}
            if any(fields.values()):
                contributors={item for entry in (*families.values(),*ordinary.values())
                              if entry.get('active',True) is True
                              and any(fields.get(key,0)*value>0 for key,value in entry['fields'].items() if key in ATTRIBUTES)
                              for item in entry['sources']}
                desired['attributes']=dict(logical_key='attributes',fields=fields,filters={},attribute_cap=cap,
                    sources=sorted(contributors),planned_final_attributes=final)
        def special(key,fields,**extra):
            desired['special:'+key]=dict(logical_key='special:'+key,fields=fields,filters={},**extra)
        for key,resource in (('full_hp_attack','hp'),('partial_fp_attack','fp')):
            if key not in specials:continue
            current=p['resources'].get(resource)
            maximum=p['resources'].get('max_'+resource)
            if current is None or maximum is None or maximum<=0 or not 0<=current<=maximum:
                special(key,{},requires=[resource+'_current_and_maximum'])
                continue
            if (current==maximum)==(key=='full_hp_attack'):
                rate=self.config['darknightSpecialCosts'][key]['attackMultiplier']
                special(key,{field:rate**len(specials[key]) for field in ATTACK})
        if 'critical' in specials:
            multiplier=self.config['darknightSpecialCosts']['criticalPenalty']['multiplier']**len(specials['critical'])
            special('critical',{field:multiplier for field in ATTACK},filters_override={'throwAttackParamChange':1,'stateInfo':367})
            desired['special:critical']['filters']=desired['special:critical'].pop('filters_override')
        if 'combo_fatigue' in specials and p['combo'] is None:
            special('combo_fatigue',{},requires=['combo_stage'])
        elif 'combo_fatigue' in specials and p['combo']:
            special('combo_fatigue',{'staminaRecoverChangeSpeed':self.config['darknightSpecialCosts']['comboFatigue']['staminaRecoveryOffsets'][p['combo']-1]})
        for key,rule_name,count in (('rune_burden','runeBurden',p['resources'].get('runes')),
                                    ('grace_burden','newGracePenalty',self.state['teams'][p['team']].get('native_grace_count',len(self.state['teams'][p['team']]['graces'])))):
            if key not in specials:continue
            if key=='grace_burden' and not self.state['teams'][p['team']]['grace_history_known']:
                special(key,{},requires=['team_grace_count']);continue
            rule=self.config['darknightSpecialCosts'][rule_name]
            if count is None:
                special(key,{},requires=['rune_balance']);continue
            step=rule['runesPerStep'] if key=='rune_burden' else rule['gracesPerStep']
            penalty=min(rule['maximumPenalty'],int(count//step)*rule['attackReductionPerStep'])
            if penalty:special(key,{field:(1-penalty)**len(specials[key]) for field in ATTACK})
        rule=self.config['darknightSpecialCosts']['nearbyAilmentBacklash']
        for key,expiry in p['backlash'].items():
            if key in specials and expiry>now:
                special(key,{**{f:rule['attackMultiplier']**len(specials[key]) for f in ATTACK},
                             **{f:rule['incomingDamageMultiplier'] for f in PHYSICAL+ELEMENT}},expires_at_ms=expiry)
        team=self.state['teams'][p['team']];expiries=[t for t in team['rescue_expiries'] if t>now/1000]
        remote=[t/1000 for t in p.get('invite_rescue_expiries_ms',[]) if t>now]
        expiries=sorted(expiries+remote)[-self.config['darknightSpecialCosts']['rescueHpPenalty']['maxStacks']:]
        if expiries and not p['dead']:
            reduction=self.config['darknightSpecialCosts']['rescueHpPenalty']['perStackMaxHpReduction']
            special('team_rescue',{'maxHpRate':round(1-len(expiries)*reduction,12)},
                    expires_at_ms=int(min(expiries)*1000),stack_expiries_ms=[int(t*1000) for t in expiries])
        for source,payload in desired.items():
            if ':' in source:
                prefix,key=source.split(':',1)
                payload['logical_key']=prefix+'.'+(key.zfill(2) if prefix=='positive' and key.isdecimal() else key)
        return desired,families,ordinary

    def _new_intent(self,player,source,kind,payload,origin,**extra):
        self.db.execute('UPDATE core_intents SET current=0 WHERE run=? AND player=? AND source=?',(self.run,player,source))
        row=self.db.execute('INSERT INTO core_intents(run,player,source,body,origin,ack,current) VALUES(?,?,?,?,?,?,1)',
                           (self.run,player,source,'',origin,None))
        iid='ne:'+self.instance+':'+str(row.lastrowid)
        p=self._player(player)
        expected=extra.pop('expected',self._expected(p))
        expected['source_revision']=row.lastrowid
        body=dict(v=1,id=iid,run=self.run,player=player,kind=kind,source_key=source,payload=payload,
                  team=p['team'],expected=expected,**extra)
        if 'expires_at_ms' in payload:body['expires_at_ms']=payload['expires_at_ms']
        self.db.execute('UPDATE core_intents SET body=? WHERE ordinal=?',(canonical(body),row.lastrowid))
        return body

    def _reconcile(self,origin):
        # Keep old receipts, but never offer a one-shot action against a known
        # different life, actor, or binding after a rebind or journal rebuild.
        for row in self.db.execute("SELECT ordinal,player,body FROM core_intents WHERE run=? AND current=1 AND source LIKE 'event:%'",(self.run,)).fetchall():
            body=json.loads(row['body'])
            if not self._action_scope_current(body['expected'],self.state['players'][row['player']]):
                self.db.execute('UPDATE core_intents SET current=0 WHERE ordinal=?',(row['ordinal'],))
        for player,p in self.state['players'].items():
            desired,_,_=self._desired(player)
            # Some conditional effects still require a current resource observation.
            desired={key:value for key,value in desired.items() if not value.get('requires')}
            for item,w in self.state['weapons'].items():
                if w['owner']==player and w['affix'] is not None:
                    desired['attachment:'+item]=dict(logical_key='attachment:'+item,affix=w['affix'],quality=w['quality'],affix_quality=w['affix_quality'],
                        preserve_original_effects=True,replace_namespace='Nightembers',item=item,item_revision=w.get('item_revision'))
                    ordinary=w['affix'].get('ordinary')
                    if ordinary and ordinary.get('native_source'):
                        desired['attachment:'+item]['native_ordinary']=dict(key=ordinary['key'],quality=ordinary['quality'])
            previous={r['source']:r for r in self.db.execute('SELECT * FROM core_projection WHERE run=? AND player=?',(self.run,player))}
            for source,payload in desired.items():
                encoded=canonical(dict(payload=payload,epoch=p['epoch'],actor_epoch=p['actor_epoch'],binding_epoch=p['binding_epoch']))
                if source in previous and previous[source]['payload']==encoded:continue
                kind='attachment.replace' if source.startswith('attachment:') else 'effect.upsert'
                extra={'item':payload['item']} if kind=='attachment.replace' else {}
                if kind=='attachment.replace' and payload.get('item_revision') is not None:
                    extra['expected']=self._expected(p)|{'item_revision':payload['item_revision']}
                intent=self._new_intent(player,source,kind,payload,origin,**extra)
                self.db.execute('INSERT OR REPLACE INTO core_projection VALUES(?,?,?,?,?)',
                    (self.run,player,source,encoded,intent['id']))
            for source in previous.keys()-desired.keys():
                if source.startswith('attachment:'):
                    # Transfer/drop removes actor binding, never erases the durable item's affix.
                    self.db.execute('UPDATE core_intents SET current=0 WHERE run=? AND player=? AND source=?',(self.run,player,source))
                else:self._new_intent(player,source,'effect.remove',dict(logical_key=source),origin)
                self.db.execute('DELETE FROM core_projection WHERE run=? AND player=? AND source=?',(self.run,player,source))
        for action in self.actions:
            native=action['key']=='rune_proc' and 'native_trigger' in action['payload']
            opportunity=action['key']=='rune_proc' and 'opportunity_id' in action['payload']
            key=(canonical(['native-proc',action['payload']['native_trigger'],action['player'],action['key']]) if native else
                 canonical(['rune-opportunity',action['payload']['opportunity_id'],action['player'],action['key']]) if opportunity else
                 canonical([action['event'],action['player'],action['key']]))
            if self.db.execute('SELECT 1 FROM core_actions WHERE run=? AND key=?',(self.run,key)).fetchone():continue
            if native:
                # A legacy outbox used the transport event ID. Link that
                # existing action before considering a late duplicate.
                prior=self.db.execute("SELECT event FROM core_events WHERE run=? AND json_extract(input,'$.type')='attack.native_proc' AND json_extract(input,'$.payload.native_trigger')=?",
                                      (self.run,action['payload']['native_trigger'])).fetchall()
                old=None
                for event_row in prior:
                    old_key=canonical([event_row['event'],action['player'],action['key']])
                    old=self.db.execute('SELECT intent_id FROM core_actions WHERE run=? AND key=?',(self.run,old_key)).fetchone()
                    if old:
                        prior_body=self.db.execute("SELECT body FROM core_intents WHERE json_extract(body,'$.id')=?",(old['intent_id'],)).fetchone()
                        if prior_body:
                            saved=json.loads(prior_body['body'])
                            valid=saved.get('player')==action['player'] and saved.get('payload',{}).get('native_trigger')==action['payload']['native_trigger']
                        else:
                            valid=(old['intent_id']=='expired-before-application' and
                                   (not event_row['event'].startswith('native-proc:') or event_row['event']=='native-proc:'+action['payload']['native_trigger']))
                            if old['intent_id']=='expired-before-application' and not valid:
                                raise ValueError('Ambiguous legacy rune action requires reconciliation')
                        if valid:
                            self.db.execute('INSERT INTO core_actions VALUES(?,?,?)',(self.run,key,old['intent_id']))
                            break
                        old=None
                if not old:
                    # Transitional semantic keys shared the old three-element
                    # namespace. Trust one only when its saved intent proves
                    # the trigger, or an expired sentinel cannot be a legacy
                    # event-ID collision.
                    previous_name='native-proc:'+action['payload']['native_trigger']
                    previous_key=canonical([previous_name,action['player'],action['key']])
                    candidate=self.db.execute('SELECT intent_id FROM core_actions WHERE run=? AND key=?',(self.run,previous_key)).fetchone()
                    if candidate:
                        prior_body=self.db.execute("SELECT body FROM core_intents WHERE json_extract(body,'$.id')=?",(candidate['intent_id'],)).fetchone()
                        if prior_body:
                            saved=json.loads(prior_body['body'])
                            valid=saved.get('player')==action['player'] and saved.get('payload',{}).get('native_trigger')==action['payload']['native_trigger']
                        else:
                            collision=self.db.execute('SELECT input FROM core_events WHERE run=? AND event=?',(self.run,previous_name)).fetchone()
                            valid=(candidate['intent_id']=='expired-before-application' and
                                   (not collision or json.loads(collision['input']).get('payload',{}).get('native_trigger')==action['payload']['native_trigger']))
                        if valid:
                            old=candidate;self.db.execute('INSERT INTO core_actions VALUES(?,?,?)',(self.run,key,old['intent_id']))
                if old:continue
            if not self._action_scope_current(action['expected'],self.state['players'][action['player']]):
                self.db.execute('INSERT INTO core_actions VALUES(?,?,?)',(self.run,key,'expired-before-application'))
                continue
            # Actions are event-local deltas; historical replay cannot turn them into current resources.
            extra={'expected':action['expected']}
            intent=self._new_intent(action['player'],'event:'+key,action['kind'],action['payload'],origin,**extra)
            self.db.execute('INSERT INTO core_actions VALUES(?,?,?)',(self.run,key,intent['id']))

    def handle_event(self,event):
        return self._handle_event(event,transactional=True)

    def _handle_event(self,event,*,transactional):
        for key in ('id','run','player','type'):
            if not isinstance(event.get(key),str) or not event[key]:raise ValueError('Missing authoritative '+key)
        if event.get('v')!=1 or event.get('origin') not in ('game','replay') or event['type'] not in TYPES:
            raise ValueError('Invalid contract version, origin or event type')
        if type(event.get('time_ms')) is not int or event['time_ms']<0 or not isinstance(event.get('payload'),dict):raise ValueError('Monotonic run milliseconds and object payload required')
        if any(key not in event['payload'] for key in TYPES[event['type']]):raise ValueError('Missing required event payload field')
        sequence=event.get('sequence')
        if sequence is not None and (type(sequence) is not int or sequence<0):raise ValueError('Invalid event sequence')
        self.run=event['run'];encoded=canonical(event)
        if transactional:self.db.execute('BEGIN IMMEDIATE')
        try:
            prior=self.db.execute('SELECT input FROM core_events WHERE run=? AND event=?',(self.run,event['id'])).fetchone()
            if prior:
                if prior['input']!=encoded:raise ValueError('Event ID reused with different content')
                if transactional:self.db.commit()
                return self._result(self.run,duplicate=True)
            row=self.db.execute('INSERT INTO core_events(run,event,input,time_ms,sequence) VALUES(?,?,?,?,?)',
                (self.run,event['id'],encoded,event['time_ms'],sequence))
            order=[event['time_ms'],sequence if sequence is not None else row.lastrowid,row.lastrowid]
            self.state=self._load(self.run,before_ordinal=row.lastrowid) or self._empty();self.actions=[]
            if self.state['buffered'] or self.state['last_order'] is not None and order<self.state['last_order']:
                self.state=self._replay_base(self.run)
                records=self.db.execute('SELECT * FROM core_events WHERE run=? ORDER BY time_ms,COALESCE(sequence,ordinal),ordinal',(self.run,)).fetchall()
                pending=[]
                for record in records:
                    e=json.loads(record['input']);self.state['now_ms']=max(self.state['now_ms'],e['time_ms'])
                    try:self._reduce(e)
                    except Dependency as exc:pending.append((e,str(exc)))
                # Logical timestamps must put prerequisite observations first.
                # Do not replay an old equip after a later death just to drain a queue.
                self.state['buffered']=[dict(id=e['id'],reason=reason) for e,reason in pending]
                last=records[-1];order=[last['time_ms'],last['sequence'] if last['sequence'] is not None else last['ordinal'],last['ordinal']]
            else:
                self.state['now_ms']=max(self.state['now_ms'],event['time_ms'])
                try:self._reduce(event)
                except Dependency as exc:self.state['buffered']=[dict(id=event['id'],reason=str(exc))]
            self.state['last_order']=order
            self._reconcile(event['origin'])
            self.db.execute('INSERT OR REPLACE INTO core_runs VALUES(?,?)',(self.run,canonical(self.state)))
            if transactional:self.db.commit()
            return self._result(self.run)
        except Exception:
            if transactional:self.db.rollback()
            raise

    def intent_is_current(self,intent):
        """Read-only permission to execute this exact durable intent now.

        Confirmed/stale intents are not executable again. Their historical acks
        remain intact: A must reconcile an existing applied receipt before using
        this guard for a new execution, and recheck at its native queue boundary.
        """
        if not isinstance(intent,dict):return False
        for key in ('id','run','player','source_key'):
            if not isinstance(intent.get(key),str) or not intent[key]:return False
        expected=intent.get('expected')
        if not isinstance(expected,dict):return False
        revision=expected.get('source_revision')
        if type(revision) is not int or not 0<revision<2**63:return False
        try:encoded=canonical(intent)
        except (TypeError,ValueError,RecursionError):return False
        # One SELECT observes the outbox and its projection/action registration
        # together, independent of whichever run was most recently reduced.
        row=self.db.execute('''
          SELECT i.body,i.ack,p.intent_id AS projection_id,a.intent_id AS action_id
          FROM core_intents i
          LEFT JOIN core_projection p ON p.run=i.run AND p.player=i.player AND p.source=i.source
          LEFT JOIN core_actions a ON a.run=i.run AND 'event:' || a.key=i.source
          WHERE i.ordinal=? AND i.run=? AND i.player=? AND i.source=? AND i.current=1
        ''',(revision,intent['run'],intent['player'],intent['source_key'])).fetchone()
        if row is None or row['body']!=encoded:return False
        if intent['kind']=='attachment.replace':
            tier=intent['payload'].get('affix_quality')
            if type(tier) is not int or tier not in (0,1,2):return False
        ack=json.loads(row['ack']) if row['ack'] else None
        if ack and ack['status'] in ('applied','already_applied','stale'):return False
        if intent['kind'] in ('effect.upsert','attachment.replace'):
            return row['projection_id']==intent['id']
        if intent['kind']=='effect.remove':return row['projection_id'] is None
        return row['action_id']==intent['id']

    def pending_intents(self,run,player=None):
        rows=self.db.execute('SELECT body,ack FROM core_intents WHERE run=? AND current=1 ORDER BY ordinal',(run,)).fetchall()
        result=[]
        for row in rows:
            ack=json.loads(row['ack']) if row['ack'] else None
            if ack and ack['status'] not in ('failed',):continue
            body=json.loads(row['body'])
            if body['kind']=='attachment.replace':
                tier=body['payload'].get('affix_quality')
                if type(tier) is not int or tier not in (0,1,2):continue
            if player is None or body['player']==player:result.append(body)
        return result

    def acknowledge(self,ack):
        if ack.get('status') not in ('applied','already_applied','unsupported','stale','failed') or ack.get('origin') not in ('game','replay'):
            raise ValueError('Invalid acknowledgement')
        iid=ack.get('intent_id')
        row=self.db.execute('SELECT * FROM core_intents WHERE body IS NOT NULL AND json_extract(body,\'$.id\')=?',(iid,)).fetchone()
        if row is None:raise ValueError('Unknown intent ID')
        if row['origin']!=ack['origin']:raise ValueError('Intent and acknowledgement origins must match; replay is not game application')
        old=json.loads(row['ack']) if row['ack'] else None
        if old and old['status'] in ('applied','already_applied') and ack['status'] not in ('applied','already_applied'):
            raise ValueError('Confirmed application cannot be downgraded by an older acknowledgement')
        self.db.execute('UPDATE core_intents SET ack=? WHERE ordinal=?',(canonical(ack),row['ordinal']))
        self.db.commit()
        return dict(intent_id=iid,status=ack['status'],game_applied=ack['origin']=='game' and ack['status'] in ('applied','already_applied'),current=bool(row['current']))

    def snapshot(self,run,player):
        state=self._load(run)
        if state is None or player not in state['players']:raise ValueError('Unknown run/player')
        self.run=run;self.state=state;p=state['players'][player]
        desired,families,ordinary=self._desired(player);active=[]
        item_sources=self._sources(player) if self.per_item_growth else {}
        rows=self.db.execute('SELECT p.source,p.intent_id,i.ack,i.origin FROM core_projection p JOIN core_intents i ON json_extract(i.body,\'$.id\')=p.intent_id WHERE p.run=? AND p.player=?',(run,player)).fetchall()
        for row in rows:
            if row['source'].startswith('attachment:'):continue
            ack=json.loads(row['ack']) if row['ack'] else None
            active.append(dict(source_key=row['source'],planned=desired.get(row['source']),intent_id=row['intent_id'],
                acknowledgement=ack,game_applied=bool(ack and ack['origin']=='game' and ack['status'] in ('applied','already_applied'))))
        weapons=[]
        for item,w in state['weapons'].items():
            if w['owner']==player:
                trigger=growth_event(self.descriptors[str(w['affix']['archetype'])]) if w['affix'] else None
                count=(w.get('growth',0) if self.per_item_growth else p['kills'].get(str(w['affix']['archetype']),0)) if w['affix'] else None
                limit = growth_limit(self.config,w) if self.per_item_growth and trigger else None
                effective_count = min(count,limit) if limit is not None else count
                progress_kind=('shield_parry_success' if trigger==PARRY_EVENT else 'native_trigger_or_legacy_enemy' if trigger=='enemy.defeated' else None)
                reported_trigger='growth.native_trigger_or_enemy.defeated' if trigger=='enemy.defeated' else trigger
                item_source=item_sources.get(item)
                family=str(w['affix']['archetype']) if w['affix'] else None
                item_view=({'positive_source_fields':copy.deepcopy(item_source['fields']) if item_source else None,
                            'positive_condition_active':families[family]['active'] if item_source else None}
                           if self.per_item_growth else {})
                weapons.append(dict(item=item,definition=w['definition'],quality=w['quality'],affix_quality=w['affix_quality'],affix=copy.deepcopy(w['affix']),
                    held=item in p['slots'].values(),growth_event=reported_trigger,growth_count=count,
                    growth_progress=dict(kind=progress_kind,count=effective_count,**({'limit':limit} if self.per_item_growth else {})) if progress_kind else None,
                    kills=count if self.per_item_growth and trigger=='enemy.defeated' else None,**item_view))
        team=state['teams'][p['team']]
        origin='game' if any(row['origin']=='game' for row in rows) else 'replay'
        issues=[]
        for row in self.db.execute('SELECT body,ack FROM core_intents WHERE run=? AND player=? AND current=1',(run,player)):
            ack=json.loads(row['ack']) if row['ack'] else None
            if ack is None or ack['status'] not in ('applied','already_applied'):
                issues.append(dict(intent_id=json.loads(row['body'])['id'],status=ack['status'] if ack else 'pending',reason=ack.get('reason') if ack else None))
        applied=bool(active) and all(e['game_applied'] for e in active) and not issues and not any(v.get('requires') for v in desired.values())
        return dict(v=1,origin=state['origin'] or origin,status='waiting_dependency' if state['buffered'] else 'acknowledged' if applied else 'planned',run=run,player=player,
            profile=state['profile'],growth_epoch=p['epoch'],actor_epoch=p['actor_epoch'],binding_epoch=p['binding_epoch'],weapons=weapons,
            family_growth=copy.deepcopy(p['kills']),family_benefits=families,ordinary_negatives=ordinary,
            growth_scope=self.growth_scope,
            **({'item_growth':{w['item']:w['growth_progress']['count'] for w in weapons if w['growth_progress'] is not None}} if self.per_item_growth else {}),
            family_growth_events={family:('growth.native_trigger_or_enemy.defeated' if growth_event(self.descriptors[family])=='enemy.defeated' else growth_event(self.descriptors[family])) for family in p['kills']},
            resources=copy.deepcopy(p['resources']),actual_attributes=p['actual_attributes'],
            actual_attributes_reason=None if p['actual_attributes'] is not None else 'actual_attribute_observation_missing',
            planned_final_attributes=desired.get('attributes',{}).get('planned_final_attributes'),
            blocked_effects={key:value for key,value in desired.items() if value.get('requires')},
            application_issues=issues,
            active_effects=active,pending_intents=self.pending_intents(run,player),
            grace_count=team.get('native_grace_count',len(team['graces'])) if team['grace_history_known'] else None,grace_history_known=team['grace_history_known'],rescue_expiries_ms=[int(x*1000) for x in team['rescue_expiries'] if x>state['now_ms']/1000],
            capabilities=dict(rules=True,application='external-adapter'),game_applied=applied)

    def _result(self,run,duplicate=False):
        state=self._load(run)
        return dict(intents=self.pending_intents(run),views=[self.snapshot(run,p) for p in state['players']],
            status=dict(state='waiting_dependency' if state['buffered'] else 'ended' if state['ended'] else 'planned',
                        duplicate=duplicate,buffered=state['buffered'],game_applied=False))


def replay(events,database,config=None,**kwargs):
    core=GameplayCore(database,config,**kwargs)
    try:return [core.handle_event(event) for event in events]
    finally:core.close()


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('events',type=Path);parser.add_argument('--database',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    events=[json.loads(line) for line in args.events.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    args.output.write_text(json.dumps(replay(events,args.database),ensure_ascii=False,indent=2),encoding='utf-8')
