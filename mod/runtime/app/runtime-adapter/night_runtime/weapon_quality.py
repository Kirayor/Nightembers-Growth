"""Exact weapon rarity lookup from exported real PARAM rows.

Mirrors this executable's EA7FC0/EA9A60 row selection and 6A4E32 rarity
calculation. This is disk evidence for replay/building, never a live readback.
"""
import argparse
import json
from pathlib import Path
from .backend import Unavailable
from .protocol import canonical


class WeaponQualityCatalog:
    def __init__(self,weapons,reinforcements,provenance):
        if len({row['ID'] for row in weapons})!=len(weapons) or len({row['ID'] for row in reinforcements})!=len(reinforcements):
            raise ValueError('duplicate_parameter_row')
        self.weapons={row['ID']:row for row in weapons}
        self.reinforcements={row['ID']:row for row in reinforcements}
        self.provenance=dict(provenance)

    @classmethod
    def load(cls,folder):
        folder=Path(folder)
        def read(name):return json.loads((folder/name).read_text(encoding='utf-8-sig'))
        return cls(read('EquipParamWeapon.json'),read('ReinforceParamWeapon.json'),read('summary.json'))

    def resolve(self,definition):
        if type(definition) is not int or not 0<=definition<0x10000000:raise Unavailable('weapon_definition_invalid')
        base=definition//100*100;row=self.weapons.get(base)
        if not row:raise Unavailable('base_weapon_row_unavailable')
        delta=definition-base;reinforce_type=row.get('reinforceTypeId');rarity=row.get('rarity')
        if type(reinforce_type) is not int or reinforce_type<0 or type(rarity) is not int or not 0<=rarity<=255:
            raise Unavailable('weapon_rarity_fields_unavailable')
        reinforcement=self.reinforcements.get(reinforce_type+delta)
        if not reinforcement:raise Unavailable('actual_reinforce_row_unavailable')
        quality=(rarity+delta)&255
        if quality not in range(4):raise Unavailable('weapon_rarity_outside_gameplay_core')
        return {'definition':definition,'base_definition':base,'reinforce_row':reinforce_type+delta,'base_rarity':rarity,
                'quality':quality,'provenance':self.provenance,'evidence':'disk-param-mapping','game_applied':False}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--export',type=Path,required=True)
    p.add_argument('--definition',type=int,action='append',required=True);args=p.parse_args()
    catalog=WeaponQualityCatalog.load(args.export)
    print(canonical({'status':'disk-only','records':[catalog.resolve(value) for value in args.definition]}))


if __name__=='__main__':main()
