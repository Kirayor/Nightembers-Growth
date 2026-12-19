"""Resolve B fields through C's explicit template/schema map, with no RNG."""
import json
import copy
import math
import struct

from . import REVISION
from .backend import Unavailable
from .protocol import Rejected

FORMATS={"f":(1,4),"i":(2,4),"I":(3,4),"h":(4,2),"H":(5,2),"b":(6,1),"B":(7,1)}


class NativeEffectCodec:
    """Map format is documented in HANDOFF; absent/ambiguous fields fail closed.

    A template must have exactly the intended trigger/filter semantics and no
    old growth listener. Integer status additions are encoded as integers.
    """
    def __init__(self,mapping,*,attachment_ids=None,legacy_attachment_ids=(),attachment_resolver=None,native_ordinary_resources=None,project_native_ids=()):
        if mapping.get("revision")!=REVISION or mapping.get("param_size")!=1024:
            raise Rejected("native_content_map_version_mismatch")
        self.mapping=mapping
        if attachment_resolver is not None and not callable(attachment_resolver):raise Rejected('attachment_resolver_invalid')
        self.attachment_resolver=attachment_resolver
        self.native_ordinary_resources=native_ordinary_resources
        self.project_native_ids=frozenset(project_native_ids)
        if any(type(value) is not int or not 0<value<2**31 for value in self.project_native_ids):
            raise Rejected('project_native_attachment_registry_invalid')
        self.attachment_ids=dict(attachment_ids or {})
        legacy_attachment_ids=tuple(legacy_attachment_ids)
        if any(not isinstance(k,str) or not k.startswith('attachment.') or type(v) is not int or not 0<v<2**31 for k,v in self.attachment_ids.items()):raise Rejected('attachment_id_registry_invalid')
        if any(type(v) is not int or not 0<v<2**31 for v in legacy_attachment_ids):raise Rejected('attachment_namespace_registry_invalid')
        self.attachment_namespace=set(self.attachment_ids.values())|set(legacy_attachment_ids)

    def __call__(self,intent,context):
        if intent["kind"] in ("resource.delta","ailment.add"):
            from .properties import encode_action
            return encode_action(intent,context)
        if intent["kind"]=="effect.remove":return b""
        if intent['kind']=='attachment.replace':return self.attachment(intent,context)
        if intent["kind"]!="effect.upsert":raise Unavailable("native_kind_requires_verified_resource_ailment_or_item_layout")
        payload=intent["payload"]
        if payload.get("requires"):raise Unavailable("unresolved_intent_requirements:"+",".join(payload["requires"]))
        logical=payload.get("logical_key",intent["source_key"])
        resource=self.mapping.get("resources",{}).get(logical)
        if resource is None and ":" in logical:
            prefix,key=logical.split(":",1)
            if prefix=="positive" and key.isdigit():key=f"{int(key):02d}"
            resource=self.mapping.get("resources",{}).get(prefix+"."+key)
        if not resource or resource.get("listener_free") is not True:
            raise Unavailable("verified_listener_free_native_template_unavailable:"+logical)
        if resource.get("filters",{})!=payload.get("filters",{}):
            raise Unavailable("native_template_filter_mismatch")
        actor_slot=context.get("team_actor_slot")
        ids=resource.get("template_ids")
        native_source=context.get("native_source")
        # Legacy C serialization checks have no running game context. Their
        # actor markers remain offline data; NativePipeBackend supplies origin
        # game and requires an actually observed native source before sending.
        if native_source is None and context.get("origin")!="game":
            markers=self.mapping.get("actor_sources",[])
            if type(actor_slot) is int and 0<=actor_slot<len(markers):native_source=markers[actor_slot]
        if type(actor_slot) is not int or not 0<=actor_slot<3 or not isinstance(ids,list) or len(ids)!=3:
            raise Unavailable("native_actor_resource_mapping_unavailable")
        if type(native_source) is not int or not -(2**31)<=native_source<2**31:
            raise Unavailable("observed_native_source_argument_unavailable")
        fields=payload.get("fields",{})
        if len(fields)>48:raise Unavailable("native_field_capacity_exceeded")
        packed=[];ranges=[]
        for name,value in sorted(fields.items()):
            descriptor=self.mapping.get("fields",{}).get(name)
            if not descriptor or descriptor.get("bits") is not None or descriptor.get("format") not in FORMATS:
                raise Unavailable("native_field_schema_unavailable:"+name)
            fmt=descriptor["format"];kind,width=FORMATS[fmt];offset=descriptor["offset"]
            if type(offset) is not int or not 0<=offset<=1024-width:
                raise Rejected("native_field_offset_outside_row")
            if any(offset<end and start<offset+width for start,end in ranges):
                raise Rejected("native_field_schema_overlap")
            ranges.append((offset,offset+width))
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
                raise Rejected("native_field_value_invalid")
            if fmt!="f" and type(value) is not int:
                raise Rejected("native_integer_field_requires_integer")
            try:raw=struct.pack("<"+fmt,value)
            except (struct.error,OverflowError):raise Rejected("native_field_value_out_of_range") from None
            bits=int.from_bytes(raw,"little")
            packed.append(struct.pack("<3I",offset,bits,kind))
        return struct.pack("<IiiI",1,ids[actor_slot],native_source,len(packed))+b"".join(packed)

    def attachment(self,intent,context):
        p=intent['payload'];item=intent.get('item');binding=context.get('items',{}).get(item)
        if p.get('requires'):raise Unavailable('unresolved_attachment_requirements')
        if p.get('preserve_original_effects') is not True or p.get('replace_namespace')!='Nightembers' or p.get('item')!=item:
            raise Unavailable('attachment_namespace_preservation_required')
        if not binding or binding.get('evidence')!='verified_hook' or binding.get('domain_item')!=item or binding.get('item_key_origin')!='identity_journal' or binding.get('owner')!=intent['player'] or binding.get('actor_epoch')!=context['actor_epoch']:
            raise Unavailable('verified_native_item_owner_binding_unavailable')
        revision=intent.get('expected',{}).get('item_revision')
        if type(revision) is not int or revision<=0 or binding.get('item_revision')!=revision:
            raise Unavailable('native_item_revision_changed')
        if not (context.get('attachment_refresh_verified') is True or context.get('attachment_identity_only') is True) or context.get('legacy_listeners_suppressed') is not True:
            raise Unavailable('attachment_actor_refresh_or_legacy_suppression_unverified')
        # C resolves identity metadata from B's saved affix/tier. Identity
        # attachments do not apply ordinary/special gameplay outputs. Resolve on
        # copies: changing a persisted B intent would invalidate its signature.
        keys=p.get('attachment_resources')
        if self.attachment_resolver is not None:
            try:resolved=self.attachment_resolver(copy.deepcopy(p.get('affix')),copy.deepcopy(p.get('affix_quality')),dict(self.attachment_ids))
            except (ValueError,TypeError,KeyError) as exc:raise Unavailable('attachment_content_resolution_unavailable:'+str(exc)) from None
            if keys is not None and keys!=resolved:raise Unavailable('attachment_resource_identity_conflict')
            keys=resolved
        if not isinstance(keys,list) or not 1<=len(keys)<=3 or any(not isinstance(key,str) for key in keys) or len(set(keys))!=len(keys):
            raise Unavailable('resolved_attachment_resources_unavailable')
        try:targets=[self.attachment_ids[key] for key in keys]
        except (KeyError,TypeError):raise Unavailable('coordinator_attachment_resource_unavailable') from None
        if any(type(n) is not int or not 0<n<2**31 for n in targets) or len(set(targets))!=len(targets):raise Rejected('attachment_resource_invalid')
        before=binding.get('attach_slots');numbers=[binding.get(k) for k in ('item_key','handle','definition')]
        if not isinstance(before,list) or len(before)!=3 or any(type(n) is not int or not -(2**31)<=n<2**31 for n in before):raise Unavailable('observed_attachment_slots_unavailable')
        if any(type(n) is not int for n in numbers) or not 0<numbers[0]<2**64 or any(not 0<=n<2**32 for n in numbers[1:]):raise Unavailable('native_item_domain_handle_unavailable')
        if any(n in self.project_native_ids for i,n in enumerate(before) if i==0):
            raise Unavailable('project_native_ordinary_requires_cost_slot')
        after=[-1 if n in self.attachment_namespace or n in self.project_native_ids else n for n in before]
        previous=binding.get('native_ordinary_projection')
        if previous is not None:
            if (not isinstance(previous,dict) or previous.get('slot') not in (1,2) or type(previous.get('attachment_id')) is not int or
                before[previous['slot']]!=previous['attachment_id']):raise Unavailable('native_ordinary_owned_projection_changed')
            after[previous['slot']]=-1
        request=p.get('native_ordinary')
        ordinary=(p.get('affix') or {}).get('ordinary')
        expected_native=bool(isinstance(ordinary,dict) and ordinary.get('native_source'))
        if expected_native!=(request is not None):raise Unavailable('native_ordinary_explicit_request_required')
        if request is not None or previous is not None or any(n in self.project_native_ids for n in before):
            if context.get('origin')=='game' and context.get('native_ordinary_verified') is not True:
                raise Unavailable('native_ordinary_execution_provider_unavailable')
        native=None
        if request is not None:
            if self.native_ordinary_resources is None:raise Unavailable('native_ordinary_C_resources_unavailable')
            try:native=self.native_ordinary_resources.resolve(copy.deepcopy(request),copy.deepcopy(p.get('affix')),p.get('affix_quality'))
            except (ValueError,TypeError,KeyError) as exc:raise Unavailable('native_ordinary_content_resolution:'+str(exc)) from None
            if native in self.attachment_namespace and native not in self.project_native_ids:
                raise Unavailable('native_ordinary_global_namespace_collision')
            if native in after:raise Unavailable('native_ordinary_foreign_duplicate_attachment')
            targets=[target for target in targets if target!=native]
        if any(target in self.project_native_ids for target in targets):
            raise Unavailable('project_native_ordinary_explicit_request_required')
        ordinary_ids={self.attachment_ids[key] for key in keys
                      if key.startswith(('attachment.ordinary.', 'attachment.identity.attribute_pair.'))}
        ordered=[target for target in targets if target not in ordinary_ids]
        ordered.extend(target for target in targets if target in ordinary_ids)
        if native is not None:ordered.append(native)
        # Fill only available slots: positive, special (when present), ordinary.
        free=[index for index,value in enumerate(after) if value==-1]
        if len(ordered)>len(free):raise Unavailable('attachment_capacity_preserves_foreign_slots')
        for index,target in zip(free,ordered):after[index]=target
        return struct.pack('<IIQII3i3i',1,0,*numbers,*before,*after)
