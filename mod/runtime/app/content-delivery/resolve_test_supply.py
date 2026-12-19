"""Match A-verified test pickup observations to fixed sample plans.

This is a content lookup, not an event source or an identity verifier. A must
establish that the custom ID and complete attachment observation refer to the
same durable item, then pass that evidence explicitly; missing evidence fails
closed. A and B own event acceptance, persistence and application.
"""
import copy
from attachment_resources import REVISION, resolve_attachment_resources


def build_bindings(catalog,ids,bundle):
    if bundle.get('revision')!=REVISION or bundle.get('schema')!=1:
        raise ValueError('attachment_bundle_version_mismatch')
    positive_ids=bundle['attachment_ids']
    markers={key:value for key,value in ids.items() if key.startswith('test.marker.')}
    if any(type(value) is not int or value<=0 for value in markers.values()):raise ValueError('invalid_marker_ids')
    if len(set(markers.values()))!=len(markers) or set(markers.values())&set(positive_ids.values()):
        raise ValueError('attachment_namespace_collision')
    bindings={}
    for offer in catalog['offers']:
        custom=ids[offer['customKey']]
        if type(custom) is not int or custom<=0 or str(custom) in bindings:raise ValueError('duplicate_custom_id')
        key=resolve_attachment_resources(offer['affix'],offer['quality'],positive_ids)[0]
        if key!='attachment.'+offer['positive'] or ids.get(key)!=positive_ids[key]:
            raise ValueError('positive_attachment_mismatch')
        expected=[positive_ids[key]]+[markers['test.marker.'+marker] for marker in offer['markers']]
        if len(set(expected))!=len(expected):raise ValueError('ambiguous_sample_attachments')
        bindings[str(custom)]={'sample_key':offer['key'],'positive_key':key,'attachment_ids':expected,
                               'weapon_definition':offer['weapon'],'initial_quality':offer['quality'],
                               'affix_quality':offer['quality'],'affix':copy.deepcopy(offer['affix'])}
    return {'schema':1,'revision':REVISION,'bindings':bindings,'status':'candidate-identities-not-game-observations'}


def resolve_observed_sample(binding_map,observation,bundle):
    """Return a candidate only for a complete, verified observation from A.

    observation requires origin, stable_item, same_item_verified,
    custom_id_verified, attachments_complete_verified, quality_verified,
    observed_custom_id, observed_attachment_ids and observed_quality. An
    optional observed_base_weapon_definition must have separate verification.
    The verification booleans are A's assertions;
    this lookup cannot establish them. It never returns game_applied=true.
    """
    def unavailable(reason):return {'status':'unavailable','reason':reason,'game_applied':False}
    if not isinstance(binding_map,dict) or binding_map.get('schema')!=1 or binding_map.get('revision')!=REVISION:
        return unavailable('binding_map_invalid')
    if not isinstance(bundle,dict) or bundle.get('schema')!=1 or bundle.get('revision')!=REVISION:
        return unavailable('attachment_bundle_invalid')
    if not isinstance(observation,dict) or observation.get('origin') not in ('game','replay'):
        return unavailable('observation_origin_unavailable')
    if not isinstance(observation.get('stable_item'),str) or not observation['stable_item']:
        return unavailable('stable_item_unavailable')
    checks=('same_item_verified','custom_id_verified','attachments_complete_verified','quality_verified')
    if any(observation.get(key) is not True for key in checks):return unavailable('verified_observation_required')
    custom=observation.get('observed_custom_id');attachments=observation.get('observed_attachment_ids')
    if type(custom) is not int or custom<=0:return unavailable('observed_custom_id_unavailable')
    if not isinstance(attachments,list) or any(type(value) is not int or value==0 or value < -1 for value in attachments):
        return unavailable('observed_attachments_unavailable')
    found=binding_map.get('bindings',{}).get(str(custom))
    if not isinstance(found,dict):return unavailable('custom_id_not_test_sample')
    if (not {'initial_quality','weapon_definition','attachment_ids','affix','affix_quality','positive_key','sample_key'}<=found.keys()
        or not isinstance(found['attachment_ids'],list) or not isinstance(found['affix'],dict)):
        return unavailable('binding_entry_invalid')
    if type(observation.get('observed_quality')) is not int or observation['observed_quality']!=found['initial_quality']:
        return unavailable('initial_quality_mismatch')
    if 'observed_base_weapon_definition' in observation:
        if (observation.get('base_definition_verified') is not True or
            type(observation['observed_base_weapon_definition']) is not int or
            observation['observed_base_weapon_definition']!=found['weapon_definition']):
            return unavailable('base_weapon_definition_mismatch')
    present=[value for value in attachments if value!=-1]
    if len(present)!=len(set(present)) or sorted(present)!=sorted(found['attachment_ids']):
        return unavailable('observed_attachments_mismatch')
    try:
        key=resolve_attachment_resources(found['affix'],found['affix_quality'],bundle['attachment_ids'])[0]
        if key!=found['positive_key'] or bundle['attachment_ids'][key] not in present:
            return unavailable('positive_attachment_mismatch')
    except (KeyError,TypeError,ValueError):return unavailable('positive_attachment_unavailable')
    return {'status':'matched_uncommitted','origin':observation['origin'],'stable_item':observation['stable_item'],
            'sample_key':found['sample_key'],'affix_quality':found['affix_quality'],
            'affix':copy.deepcopy(found['affix']),'game_applied':False}


def resolve_observed_legacy_sample(observation,bundle):
    """Match the single evidenced legacy sample without asserting its origin.

    A must verify one stable item, all three slots, independent item quality,
    and the normalized base definition. This function does not identify a
    purchase, synthesize a custom ID, or prove that a game effect was applied.
    """
    def unavailable(reason):return {'status':'unavailable','reason':reason,'game_applied':False}
    if not isinstance(bundle,dict) or bundle.get('schema')!=1 or bundle.get('revision')!=REVISION:
        return unavailable('attachment_bundle_invalid')
    if not isinstance(observation,dict) or observation.get('origin') not in ('game','replay'):
        return unavailable('observation_origin_unavailable')
    if not isinstance(observation.get('stable_item'),str) or not observation['stable_item']:
        return unavailable('stable_item_unavailable')
    checks=('same_item_verified','attachments_complete_verified','quality_verified','base_definition_verified')
    if any(observation.get(key) is not True for key in checks):return unavailable('verified_observation_required')
    base=observation.get('observed_base_weapon_definition');quality=observation.get('observed_quality')
    if type(base) is not int or base!=3000000:return unavailable('base_weapon_definition_mismatch')
    if type(quality) is not int or quality!=0:return unavailable('initial_quality_mismatch')
    attachments=observation.get('observed_attachment_ids')
    if (not isinstance(attachments,list) or len(attachments)!=3 or
        any(type(value) is not int for value in attachments) or sorted(attachments)!=[-1,-1,9918003]):
        return unavailable('observed_attachments_mismatch')
    custom=observation.get('observed_custom_id')
    if custom is not None and (type(custom) is not int or custom not in (-1,99034004)):
        return unavailable('legacy_custom_id_conflict')
    if custom==99034004 and observation.get('custom_id_verified') is not True:
        return unavailable('verified_custom_id_required')
    legacy=bundle.get('legacy_attachment_ids')
    if not isinstance(legacy,list) or legacy.count(9918003)!=1:return unavailable('legacy_attachment_unavailable')
    affix={'archetype':3,'kind':'blessing','ordinary':None,'special':None}
    try:
        key=resolve_attachment_resources(affix,0,bundle['attachment_ids'])[0]
        if key!='attachment.positive.03.blessing.white' or bundle['attachment_ids'][key]!=9801018:
            return unavailable('positive_attachment_mismatch')
        if 9918003 in bundle['attachment_ids'].values():return unavailable('attachment_namespace_ambiguous')
    except (KeyError,TypeError,ValueError):return unavailable('positive_attachment_unavailable')
    return {'status':'matched_uncommitted','origin':observation['origin'],'stable_item':observation['stable_item'],
            'sample_key':'legacy.positive.03.blessing.white','affix_quality':0,'affix':affix,
            'identity_source':'verified_legacy_attachment_quality_base','game_applied':False}
