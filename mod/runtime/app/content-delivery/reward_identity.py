"""Recover the generation result from the actual attachment IDs on a reward."""
import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def catalog():
    data=json.loads(Path(__file__).with_name('reward-variants.json').read_text(encoding='utf8'))
    branches=json.loads(Path(__file__).with_name('parry-reward-variants.json').read_text(encoding='utf8'))
    data['branches']=branches['variants']
    data['role_pair_tables']=branches.get('rolePairTables',{})
    data['pools'].update(branches['pools'])
    return data


@lru_cache(maxsize=1)
def reward_origins():
    return json.loads(Path(__file__).with_name('reward-origin-weapons.json').read_text(encoding='utf8'))


def generated_attachments(custom_id, base_definition, slots, *, loaded_target=None):
    data=catalog()
    index=custom_id-data['first']
    if str(custom_id) in data['branches']:
        expected,tables=data['branches'][str(custom_id)]
    elif 0<=index<len(data['variants']):
        expected,tables=data['variants'][index]
    else:
        if (loaded_target is not None and loaded_target!=base_definition and reward_origins().get(str(base_definition))!=loaded_target):
            raise ValueError('native_loaded_custom_target_mismatch')
        return None
    if loaded_target is not None and loaded_target!=expected:
        raise ValueError('native_loaded_custom_target_mismatch')
    if expected != base_definition:
        origins = reward_origins()
        origin = origins.get(str(base_definition))
        # Elemental variants of a weapon may both point to its next smithing tier.
        # Sharing a smithing target alone cannot identify the original weapon.
        same_affinity_family = (
            expected % 10000 == 0
            and base_definition - expected in range(100, 1200, 100)
            and origin is not None
            and origin == origins.get(str(expected))
        )
        if loaded_target != expected or not (origin == expected or same_affinity_family):
            raise ValueError('reward_base_definition_mismatch')
    result=[]
    for index,table in enumerate(tables):
        if index==1 and 96000000<=custom_id<96018323:
            table=data['role_pair_tables'].get(str(result[0]),table)
        choices=data['pools'][str(table)]
        actual=[value for value in slots if value in choices]
        if len(actual)!=1:
            raise ValueError('reward_attachment_not_resolved')
        result.append(actual[0])
    return result+[-1]*(3-len(result))
