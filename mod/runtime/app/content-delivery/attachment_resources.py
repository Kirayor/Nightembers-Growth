"""Resolve saved positive affix identities to coordinator-owned attachment keys.

This module does not draw, mutate an intent, infer a gold affix tier, or encode
ordinary/special negatives into native descriptions.
"""
import json
import re
from pathlib import Path

DEFAULT_BUNDLE=Path(__file__).resolve().parent/'attachment-resources.json'
REVISION='2026-10-28-delivery-v1'
VARIANTS={(0,'blessing'):'blessing.white',(1,'blessing'):'blessing.blue',
          (2,'blessing'):'blessing.purple',(1,'twilight'):'twilight.blue',
          (2,'twilight'):'twilight.purple',(2,'darknight'):'darknight.purple'}

def load_attachment_resources(path=DEFAULT_BUNDLE):
    bundle=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if bundle.get('revision')!=REVISION or bundle.get('schema')!=1:
        raise ValueError('attachment_bundle_version_mismatch')
    ids=bundle.get('attachment_ids');legacy=bundle.get('legacy_attachment_ids')
    if not isinstance(ids,dict) or not isinstance(legacy,list):raise ValueError('attachment_bundle_invalid')
    if any(not isinstance(k,str) or not k.startswith('attachment.') or type(v) is not int or not 0<v<2**31 for k,v in ids.items()):
        raise ValueError('attachment_id_registry_invalid')
    if len(ids.values())!=len(set(ids.values())) or any(type(v) is not int or not 0<v<2**31 for v in legacy):
        raise ValueError('attachment_namespace_invalid')
    if len(legacy)!=len(set(legacy)) or set(legacy)&set(ids.values()):raise ValueError('attachment_namespace_collision')
    return bundle

def resolve_attachment_resources(affix,affix_quality,attachment_ids):
    """Return the one positive identity key, or raise ValueError if unknown.

    affix_quality is the explicitly persisted affix tier: 0/1/2 or
    white/blue/purple. Weapon quality is never used as a substitute.
    """
    if not isinstance(affix,dict):raise ValueError('saved_affix_required')
    if isinstance(affix_quality,str):affix_quality={'white':0,'blue':1,'purple':2}.get(affix_quality)
    if type(affix_quality) is not int or affix_quality not in (0,1,2):raise ValueError('explicit_affix_quality_required')
    kind=affix.get('kind')
    if not isinstance(kind,str) or (affix_quality,kind) not in VARIANTS:raise ValueError('affix_form_or_tier_unavailable')
    family=affix.get('archetype')
    if type(family) is int and family>=0:family=f'{family:02d}'
    elif isinstance(family,str) and family.isascii() and family.isdecimal():family=f'{int(family):02d}'
    elif not isinstance(family,str) or not re.fullmatch(r'[a-z][a-z0-9_]*',family):raise ValueError('affix_family_unavailable')
    key='attachment.positive.'+family+'.'+VARIANTS[(affix_quality,kind)]
    if not isinstance(attachment_ids,dict) or key not in attachment_ids:raise ValueError('attachment_resource_unavailable')
    ident=attachment_ids[key]
    if type(ident) is not int or not 0<ident<2**31:raise ValueError('attachment_id_registry_invalid')
    return [key]

def resolve_attachment_intent_for_codec(intent,attachment_ids):
    """Return a local codec input without changing B's persisted intent.

    The caller must perform B's exact-intent current/revision checks on the
    original before passing this derived view to A's codec. Failures must be
    reported unavailable by the runtime, never persisted as a new decision.
    """
    if not isinstance(intent,dict) or intent.get('kind')!='attachment.replace' or not isinstance(intent.get('payload'),dict):
        raise ValueError('attachment_intent_required')
    payload=dict(intent['payload'])
    payload['attachment_resources']=resolve_attachment_resources(payload.get('affix'),payload.get('affix_quality'),attachment_ids)
    result=dict(intent);result['payload']=payload
    return result

def classify_attachment_id(ident,bundle):
    """Unknown IDs stay unknown; no ID-range or foreign-ownership inference."""
    if type(ident) is not int:return 'unknown'
    if ident in bundle['attachment_ids'].values():return 'current_nightembers'
    if ident in bundle['legacy_attachment_ids']:return 'confirmed_legacy_candidate'
    return 'unknown'
