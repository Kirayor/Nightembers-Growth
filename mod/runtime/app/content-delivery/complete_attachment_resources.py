"""Resolve saved identities to staged attachment metadata; never draw effects."""
import re
from attachment_resources import resolve_attachment_resources


def resolve_complete_attachment_resources(affix, affix_quality, attachment_ids):
    # Derive on copies in the caller; do not modify the signed B intent.
    keys=resolve_attachment_resources(affix,affix_quality,attachment_ids)
    tier={'blue':1,'purple':2}.get(affix_quality,affix_quality)
    kind=affix['kind'];ordinary=affix.get('ordinary');special=affix.get('special')
    if kind=='blessing':
        if ordinary is not None or special is not None:raise ValueError('blessing_cost_identity_invalid')
        return keys
    if not isinstance(ordinary,dict) or not isinstance(ordinary.get('key'),str):raise ValueError('saved_ordinary_identity_required')
    if type(tier) is not int or tier not in (1,2) or type(ordinary.get('quality')) is not int or not 1<=ordinary['quality']<=tier:raise ValueError('ordinary_affix_tier_mismatch')
    tier=ordinary['quality']
    name=ordinary['key']
    specific=None
    if name.startswith('attribute_pair:'):
        parts=name.removeprefix('attribute_pair:').split(',')
        if len(parts)!=2 or not all(parts) or parts[0]==parts[1]:raise ValueError('saved_attribute_pair_invalid')
        specific=f"attachment.identity.attribute_pair.{parts[0]}.{parts[1]}.{'blue' if tier==1 else 'purple'}"
        if any(k.startswith('attachment.identity.attribute_pair.') for k in attachment_ids) and specific not in attachment_ids:
            raise ValueError('attribute_pair_identity_unavailable')
        name='attribute_pair'
    if name.startswith('native.'):
        if not re.fullmatch(r'native\.[1-9][0-9]*',name):raise ValueError('saved_native_ordinary_identity_invalid')
        # The native attachment is resolved independently and owned per item;
        # never add its ID to the global Nightembers identity namespace.
    else:
        key=specific if specific in attachment_ids else f"attachment.ordinary.{name}.{'blue' if tier==1 else 'purple'}"
        if key not in attachment_ids:raise ValueError('ordinary_attachment_resource_unavailable')
        keys.append(key)
    if kind=='twilight':
        if special is not None:raise ValueError('twilight_special_identity_invalid')
    elif kind=='darknight':
        if not isinstance(special,dict) or not isinstance(special.get('key'),str):raise ValueError('saved_special_identity_required')
        key='attachment.special.'+special['key']
        if special['key']=='flask_pair':
            pair=special.get('pair')
            if not isinstance(pair,list) or len(pair)!=2 or any(not isinstance(v,str) for v in pair) or pair[0]==pair[1]:raise ValueError('saved_flask_pair_invalid')
            specific=f'attachment.identity.flask_pair.{pair[0]}.{pair[1]}'
            if any(k.startswith('attachment.identity.flask_pair.') for k in attachment_ids) and specific not in attachment_ids:
                raise ValueError('flask_pair_identity_unavailable')
            if specific in attachment_ids:key=specific
        if key not in attachment_ids:raise ValueError('special_attachment_resource_unavailable')
        keys.append(key)
    else:raise ValueError('affix_form_or_tier_unavailable')
    return keys
