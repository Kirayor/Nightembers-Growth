"""Serialize C's finite neutral HUD resources and authoritative group IDs."""
import importlib.util
import json
from pathlib import Path
import struct
from .protocol import ROOT

def load(directory):
    directory=Path(directory);spec=importlib.util.spec_from_file_location('nightembers_c_growth_hud',directory/'growth_hud_resources.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.GrowthHudResources(directory/'growth-hud-contract.json')

def build(directory):
    directory=Path(directory);resolver=load(directory);resources=json.loads((directory/'growth-hud-execution-resources.json').read_text(encoding='utf-8-sig'))
    groups=resolver.data['groups'];ordered=sorted(groups,key=lambda k:groups[k]['base']);rows=[]
    if len(ordered)!=35 or [groups[k]['base']for k in ordered]!=list(range(9600500,9604000,100)):raise ValueError('hud_group_ids_changed')
    for key in ordered:
        g=groups[key];entry=resources['groups'][key];raw=bytes.fromhex(entry['row_hex'])
        # The native collector accepts more IDs than the subsequent HUD icon
        # conversion (0x785c40), which rejects every ID outside this interval.
        if not 20000<=g['icon']<=20999:raise ValueError('hud_icon_outside_native_conversion_range')
        if len(raw)!=1024 or any(entry[k]!=g[k]for k in ('base','icon','maximum_exact','text_id')):raise ValueError('hud_resource_pair_mismatch')
        if struct.unpack_from('<i',raw)[0]!=g['icon'] or not raw[0x353]&8 or not raw[0x3c5]&64:raise ValueError('hud_display_layout_changed')
        rows.append(struct.pack('<ii2I1024s',g['base'],g['icon'],g['maximum_exact'],0,raw))
    return struct.pack('<8I',0x4e524855,1,0x7c5d600,0x69e0dc2a,35,16,60,0)+b''.join(rows),{'groups':ordered,'profile_bytes':36432,'source':str(directory)}
