"""Decode verified complete attachment observations without drawing an affix."""
import copy
import json
import re
from pathlib import Path

from attachment_resources import load_attachment_resources
from complete_attachment_resources import resolve_complete_attachment_resources
from native_ordinary_resources import NativeOrdinaryResources
from weapon_sources import ATTACK_FIELDS, CAST_FIELDS, resolve_loaded_capabilities
from archetypes import descriptors
from negative_pool import native_candidates, select


def load_observed_affix_resources(attachment_bundle, native_catalog, native_readback, config_path, identity_resources=None):
    """Load the portable C attachment bundle, checked native rows, and B config."""
    bundle=load_attachment_resources(attachment_bundle)
    native=NativeOrdinaryResources(native_catalog,native_readback,identity_resources)
    identities={}
    if identity_resources is not None:
        data=json.loads(Path(identity_resources).read_text(encoding='utf-8-sig'))
        for key,entry in data['identities'].items():
            if entry['kind'] in ('attribute_pair','flask_pair'):
                pair=entry.get('pair')
                if not isinstance(pair,list) or len(pair)!=2 or any(not isinstance(v,str) or not re.fullmatch(r'[A-Za-z0-9_]+',v) for v in pair) or pair[0]==pair[1]:raise ValueError('combination_identity_invalid')
                suffix='.'+entry['tier'] if entry['kind']=='attribute_pair' else ''
                if key!=f"attachment.identity.{entry['kind']}.{pair[0]}.{pair[1]}{suffix}":raise ValueError('combination_identity_invalid')
                if bundle['attachment_ids'].get(key)!=entry['id'] or entry['id'] in identities:raise ValueError('combination_identity_mismatch')
                identities[entry['id']]=copy.deepcopy(entry)
    cfg=json.loads(Path(config_path).read_text(encoding='utf-8-sig'))
    cfg=copy.deepcopy(cfg)
    candidates=native_candidates(native.data)
    by_key={entry['key']:entry for entry in candidates}
    active=cfg['ordinaryNegativePolicy']['activeGeneralKeys']
    required=[key for key in active if key.startswith('native.')]
    if len(required)!=len(set(required)) or any(key not in by_key for key in required):
        raise ValueError('native_ordinary_config_unavailable')
    cfg['ordinaryNegativePolicy']['nativeExpansion']['resolvedCandidates']=[by_key[key] for key in required]
    return {'bundle':bundle,'native':native,'config':cfg,'descriptors':descriptors(cfg),'identities':identities}


def resolve_observed_affix(observation, resources):
    """Return a complete uncommitted identity only from A-verified item facts.

    Requires origin, stable_item, same_item_verified, attachments_complete_verified,
    quality_verified, weapon_fields_verified, observed_attachment_ids (three slots),
    observed_quality (0..3), and observed_weapon_fields. Original native ordinary
    attachments additionally require native_ordinary_owned_verified. Verification
    flags are assertions from A; this function does not establish their truth.
    """
    def unavailable(reason):return {'status':'unavailable','reason':reason,'game_applied':False}
    if not isinstance(observation,dict) or observation.get('origin') not in ('game','replay'):
        return unavailable('observation_origin_unavailable')
    item=observation.get('stable_item')
    if not isinstance(item,str) or not item:return unavailable('stable_item_unavailable')
    if any(observation.get(k) is not True for k in ('same_item_verified','attachments_complete_verified','quality_verified','weapon_fields_verified')):
        return unavailable('verified_observation_required')
    slots=observation.get('observed_attachment_ids');quality=observation.get('observed_quality')
    if not isinstance(slots,list) or len(slots)!=3 or any(type(x) is not int or x==0 or x < -1 for x in slots):
        return unavailable('observed_attachments_unavailable')
    present=[x for x in slots if x!=-1]
    if len(present)!=len(set(present)):return unavailable('duplicate_attachment')
    if type(quality) is not int or quality not in (0,1,2,3):return unavailable('weapon_quality_unavailable')
    fields=observation.get('observed_weapon_fields')
    if not isinstance(fields,dict) or not set(ATTACK_FIELDS+CAST_FIELDS+('wepType','swordArtsParamId'))<=fields.keys():
        return unavailable('loaded_weapon_fields_unavailable')
    try:
        capabilities=resolve_loaded_capabilities(fields)
        ids=resources['bundle']['attachment_ids'];native=resources['native'];cfg=resources['config'];families=resources['descriptors']
        if not isinstance(ids,dict) or len(ids)!=len(set(ids.values())):return unavailable('attachment_registry_ambiguous')
        reverse={v:k for k,v in ids.items()}
        positive=[]
        for ident in present:
            key=reverse.get(ident,'')
            match=re.fullmatch(r'attachment\.positive\.([a-z0-9_]+)\.(blessing|twilight|darknight)\.(white|blue|purple)',key)
            if match:positive.append((ident,match))
        if len(positive)!=1:return unavailable('positive_attachment_not_unique')
        ident,match=positive[0];family,kind,tier_name=match.groups()
        tier={'white':0,'blue':1,'purple':2}[tier_name]
        if tier>min(quality,2):return unavailable('weapon_affix_quality_conflict')
        family_id=int(family) if family.isdecimal() else family
        if str(family_id) not in families:return unavailable('positive_family_unavailable')
        affix={'archetype':family_id,'kind':kind,'ordinary':None,'special':None}
        other=[x for x in present if x!=ident]
        expected={'blessing':0,'twilight':1,'darknight':2}.get(kind)
        if expected is None or len(other)!=expected:return unavailable('attachment_combination_incomplete')
        ordinary_candidates=[];special_candidates=[]
        cost_tiers={'blue':1,'purple':2}
        for value in other:
            key=reverse.get(value,'')
            combination=resources.get('identities',{}).get(value)
            if combination and combination['kind']=='attribute_pair' and cost_tiers[combination['tier']]<=tier:
                ordinary_candidates.append((value,'attribute_pair:'+','.join(combination['pair']),'combination',cost_tiers[combination['tier']]))
            if combination and combination['kind']=='flask_pair':
                special_candidates.append((value,'flask_pair',combination['pair']))
            ordinary=re.fullmatch(r'attachment\.ordinary\.([a-z0-9_]+)\.(blue|purple)',key)
            special=re.fullmatch(r'attachment\.special\.([a-z0-9_]+)',key)
            if ordinary and cost_tiers[ordinary.group(2)]<=tier:ordinary_candidates.append((value,ordinary.group(1),'marker',cost_tiers[ordinary.group(2)]))
            if special:special_candidates.append((value,special.group(1),None))
            # A native effect may use one identical marker for blue and purple.
            # For a fresh import use the highest compatible tier per effect key.
            # Saved instances and verified transfers retain their recorded affix upstream.
            project_tiers={}
            for (n,q),entry in native.project_entries.items():
                if q<=tier and entry['attachment_id']==value:
                    project_tiers[n]=max(q,project_tiers.get(n,0))
            for n,q in project_tiers.items():
                ordinary_candidates.append((value,n,'native_project',q))
            for n,entry in native.entries.items():
                matches=[q for label,q in cost_tiers.items() if q<=tier and entry['quality_mapping'][label]==value]
                if matches:ordinary_candidates.append((value,n,'native',max(matches)))
        if kind!='blessing':
            if len(ordinary_candidates)!=1:return unavailable('ordinary_attachment_not_unique')
            ordinary_id,ordinary_key,source,cost_tier=ordinary_candidates[0]
            if ordinary_key=='attribute_pair':return unavailable('attribute_pair_identity_unavailable')
            if source=='native' and observation.get('native_ordinary_owned_verified') is not True:
                return unavailable('native_ordinary_ownership_unverified')
            affix['ordinary']=select(families[str(family_id)],cost_tier,capabilities['capabilities'],cfg,
                                     existing_key=ordinary_key,randbelow=lambda _:(_ for _ in ()).throw(ValueError('unexpected_draw')))
            resolve_native=native.resolve_original if source=='native' else native.resolve
            if source in ('native','native_project') and resolve_native({'key':ordinary_key,'quality':cost_tier},affix,tier)!=ordinary_id:
                return unavailable('native_ordinary_mismatch')
        if kind=='darknight':
            if len(special_candidates)!=1:return unavailable('special_attachment_not_unique')
            special_id,special_key,pair=special_candidates[0]
            if special_key=='flask_pair' and pair is None:return unavailable('flask_pair_identity_unavailable')
            if special_key not in cfg['specialNegativePool']['keys']:return unavailable('special_identity_unavailable')
            affix['special']={'key':special_key}
            if pair is not None:affix['special']['pair']=list(pair)
        keys=resolve_complete_attachment_resources(affix,tier,ids)
        reconstructed=[ids[key] for key in keys]
        if kind!='blessing' and source in ('native','native_project'):reconstructed.append(ordinary_id)
        if sorted(reconstructed)!=sorted(present):return unavailable('unknown_or_ambiguous_attachment')
    except (KeyError,TypeError,ValueError,AttributeError,IndexError):
        return unavailable('identity_or_resources_unavailable')
    return {'status':'matched_uncommitted','origin':observation['origin'],'stable_item':item,
            'affix':affix,'affix_quality':tier,'identity_source':'verified_complete_attachment_ids',
            'capabilities':capabilities,'game_applied':False}
