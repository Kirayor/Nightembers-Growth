"""Resolve SwordArtsParam IDs from immutable native item snapshots.

The original 6A20B0 getter uses item+1C when nonnegative, otherwise the
loaded EquipParamWeapon+198 value. Its eventual swordArtsType return value
is a different namespace and must not be compared with generationSkillIds.
"""
import struct

from .protocol import Rejected


def resolve(item, base_skill=None):
    """base_skill, when supplied, must belong to this item's loaded weapon row."""
    if base_skill is not None and (type(base_skill) is not int or not 0 <= base_skill < 2**31):
        raise Rejected('item_base_skill_invalid')
    if not item or item.get('readable_mask') != 7:
        return None
    try:
        raw = bytes.fromhex(item['raw_hex'])
    except (KeyError, ValueError, TypeError) as exc:
        raise Rejected('item_skill_snapshot_invalid') from exc
    if len(raw) != 0x108:
        raise Rejected('item_skill_snapshot_size')
    handle, definition = struct.unpack_from('<II', raw, 8)
    if (handle, definition) != (item.get('handle'), item.get('definition')):
        raise Rejected('item_skill_identity_mismatch')
    override = struct.unpack_from('<i', raw, 0x1c)[0]
    skill = override if override >= 0 else base_skill
    return dict(override=override, param_id=skill,
                source='item_override' if override >= 0 else
                       'loaded_weapon_row' if base_skill is not None else 'base_row_unavailable')
