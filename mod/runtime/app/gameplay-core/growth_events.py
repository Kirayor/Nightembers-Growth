"""Growth triggers and normalized parry facts; no magnitudes, RNG or game reads.

GameplayCore accepts only the shared contract's types. New families are registered
only by approved configuration, never by native hints or this module's constants.
"""

KILL_EVENT='enemy.defeated'
PARRY_EVENT='parry.resolved'
SHIELD_PARRY_SOURCE='shield_parry_skill' # Published wire key; approved skills on any weapon type.
SHIELD_PARRY_FAMILY='shield_parry_growth' # Logical family key, not a native ID.
PARRY_FIELDS=('parry_id','success','success_verified','source_kind','source_verified','source_item','resolution_kind')


def growth_event(descriptor):
    if descriptor.get('temporary'):return None
    event=descriptor.get('growthEvent',KILL_EVENT)
    if event not in (KILL_EVENT,PARRY_EVENT):raise ValueError('Unsupported family growth trigger')
    return event


from growth_transition import family_caps

def growth_limit(config, weapon):
    affix = weapon.get('affix')
    if not affix or affix['kind'] == 'darknight' or affix['archetype'] == 'prosthesis':
        return None
    return family_caps(config, affix['archetype'])[weapon['affix_quality']]

def credit_held_growth(player,weapons,descriptors,event,*,per_item=False):
    """Credit each eligible held family once in the existing player counter map.

    `kills` is the persisted legacy name of that single map. Event/unit metadata
    in views distinguishes kill growth from parry growth; no parallel counter is
    created. Callers own native-event validation and semantic event deduplication.
    """
    if player['dead']:return []
    if per_item:
        credited=[]
        items = set(player['slots'].values())
        if event == KILL_EVENT and player.get('equipment_slots') is not None:
            items = {item for item in player['equipment_slots'] if item is not None}
        for item in sorted(items):
            weapon=weapons[item];affix=weapon['affix']
            if affix is not None and growth_event(descriptors[str(affix['archetype'])])==event:
                weapon['growth']=weapon.get('growth',0)+1;credited.append(item)
        return credited
    families={str(weapons[item]['affix']['archetype']) for item in player['slots'].values()
              if weapons[item]['affix'] is not None}
    credited=[]
    for family in sorted(families):
        if growth_event(descriptors[family])!=event:continue
        player['kills'][family]=player['kills'].get(family,0)+1
        credited.append(family)
    return credited


def classify_parry(payload):
    """Only verified native outcome AND approved weapon-parry source qualify.

    Localized names, timings, raw action hints and attempted casts are never
    evidence. A supplies these normalized facts from its verified resolution hook.
    Each successful melee parry qualifies; full enemy stagger is not required.
    """
    result=dict(verified=False,eligible=False,reason='missing_native_resolution',event_key=None,
                source_item=None,fingerprint=None)
    if not isinstance(payload,dict):return result
    key=payload.get('parry_id');kind=payload.get('source_kind');item=payload.get('source_item')
    if not isinstance(key,str) or not key or type(payload.get('success')) is not bool:return result
    if payload.get('success_verified') is not True:
        return result|{'reason':'success_not_verified'}
    if payload.get('source_verified') is not True:
        return result|{'reason':'source_not_verified'}
    if not isinstance(kind,str) or not kind or item is not None and (not isinstance(item,str) or not item):
        return result|{'reason':'invalid_source_identity'}
    if kind==SHIELD_PARRY_SOURCE and item is None:
        return result|{'reason':'source_item_missing'}
    resolution=payload.get('resolution_kind')
    if not isinstance(resolution,str) or not resolution:return result|{'reason':'resolution_kind_unknown'}
    result.update(verified=True,event_key=key,source_item=item,
                  fingerprint=dict(success=payload['success'],source_kind=kind,source_item=item,resolution_kind=resolution))
    if kind!=SHIELD_PARRY_SOURCE:return result|{'reason':'excluded_source'}
    if not payload['success']:return result|{'reason':'parry_unsuccessful'}
    if resolution!='melee_parry':return result|{'reason':'not_a_melee_parry'}
    return result|{'eligible':True,'reason':None}
