"""Native property cache -> actual contract values and guarded action payloads."""
import math
import struct

from .backend import Stale,Unavailable
from .protocol import ATTRIBUTES,actual_observation

AILMENTS=("poison","rot","bleed","curse","frost","sleep","madness")
FORMAT={1:"f",2:"i",3:"I",4:"h",5:"H",6:"b",7:"B"}


def value(field):
    if not field or not field.get("status") or field.get("format") not in FORMAT:return None
    fmt=FORMAT[field["format"]];width=struct.calcsize(fmt)
    raw=int(field["bits"]).to_bytes(4,"little")[:width]
    number=struct.unpack("<"+fmt,raw)[0]
    return number if not isinstance(number,float) or math.isfinite(number) else None


def observation(properties,reason="native_property_path_not_mapped"):
    fields=properties.get("values",[])
    def at(i):return value(fields[i]) if i<len(fields) else None
    raw={"actual_attributes":{name:at(7+i) for i,name in enumerate(ATTRIBUTES)},"resources":{},"ailments":{}}
    for name,index in (("hp",0),("fp",2),("stamina",4),("runes",6)):
        raw["resources"][name]={"current":at(index),"maximum":None if name=="runes" else at(index+1)}
    for i,name in enumerate(AILMENTS):
        active=at(18+3*i)
        raw["ailments"][name]={"threshold":at(16+3*i),"buildup":at(17+3*i),"active":None if active is None else bool(active)}
    result=actual_observation(raw,verified=True,reason=reason)
    result["selected_item"]={"item":None,"reason":"durable_selected_item_binding_unavailable"}
    result["selected_item_handle_candidate"]=at(15)
    result["active_effects"]=None
    return result


def encode_action(intent,context):
    fields=context.get("properties",{}).get("values",[]);p=intent["payload"]
    if context.get('rune_proc_event'):
        event=context['rune_proc_event'];packet=context['rune_proc_packet'];before=event['balance']
        if (intent['kind']!='resource.delta' or p.get('resource')!='runes' or p.get('opportunity_id')!=event['opportunity_id'] or
            intent['expected'].get('event_time_ms')!=event['run_ms'] or not event['balance_status'] or p.get('expected_current')!=before or
            type(before)is not int or before<2000 or p.get('delta')!=-2000 or p.get('target_balance')!=before-2000):
            raise Stale('native_rune_proc_action_precondition_changed')
        return struct.pack('<I3i4Q',3,before,before-2000,-2000,packet['process_started'],event['actor_epoch'],event['sequence'],event['call_id'])
    if context.get('flask_event'):
        event=context['flask_event'];packet=context['flask_packet'];current=packet['current']
        if intent['expected'].get('event_time_ms')!=event['run_ms']:raise Stale('native_flask_event_time_changed')
        if intent['kind']=='resource.delta':
            if p.get('resource')!='fp' or not current['fp_status'] or p.get('expected_current')!=current['fp']:
                raise Stale('native_flask_fp_changed')
            target=p.get('target_balance');index=7;threshold=0;remaining=current['fp']
            if type(target)is not int or not 0<=target<=remaining or p.get('delta')!=target-remaining:raise Stale('native_flask_fp_target_invalid')
            amount=target
        elif intent['kind']=='ailment.add':
            if p.get('ailment') not in AILMENTS or p['ailment']=='curse':raise Unavailable('native_flask_ailment_invalid')
            index=AILMENTS.index(p['ailment']);v=current['ailments'][p['ailment']];threshold=v['threshold'];remaining=v['remaining']
            if (type(threshold)is not int or type(remaining)is not int or threshold!=p.get('expected_threshold') or
                v['active'] is not False or v['immune'] is not False or p.get('expected_active') is not False or p.get('expected_immune') is not False or
                p.get('skip_active') is not True or p.get('refresh_active_duration') is not False):raise Stale('native_flask_ailment_precondition_changed')
            number=p.get('amount')
            if type(number)not in(int,float)or not math.isfinite(number)or not 0<number<2**31:raise Stale('native_flask_amount_invalid')
            amount=struct.unpack('<I',struct.pack('<f',number))[0]
        else:raise Unavailable('native_flask_action_kind_invalid')
        return struct.pack('<2I2i4I4Q',2,index,threshold,remaining,amount,0,0,0,packet['process_started'],event['actor_epoch'],event['sequence'],event['call_id'])
    def field(index):
        if index>=len(fields) or value(fields[index]) is None:raise Unavailable("native_property_unavailable:"+str(index))
        return fields[index],value(fields[index])
    if intent["kind"]=="resource.delta":
        index={"hp":0,"fp":2,"stamina":4,"runes":6}.get(p.get("resource"))
        if index is None:raise Unavailable("native_resource_unknown")
        current,before=field(index)
        if current["format"] not in (2,3) or type(p.get("delta")) is not int or "expected_current" not in p:raise Unavailable("native_resource_precondition_required")
        if p["expected_current"]!=before:raise Stale("native_resource_precondition_changed")
        after=before+p["delta"]
        if after<0 or after>=2**31 or p.get("target_balance",after)!=after:raise Stale("native_resource_target_invalid")
        return struct.pack("<6I",1,index,current["bits"],after,0,0)
    if intent["kind"]=="ailment.add":
        if p.get("ailment") not in AILMENTS:raise Unavailable("native_ailment_unknown")
        index=17+3*AILMENTS.index(p["ailment"])
        current,before=field(index);threshold,limit=field(index-1);_active,active=field(index+1)
        if current["format"]!=1 or threshold["format"]!=1:raise Unavailable("native_ailment_field_format_unverified")
        if p.get("expected_threshold")!=limit or p.get("expected_active")!=bool(active) or (p.get("skip_active") and active):raise Stale("native_ailment_precondition_changed")
        amount=p.get("amount")
        if not isinstance(amount,(int,float)) or not math.isfinite(amount) or amount<0:raise Stale("native_ailment_amount_invalid")
        after=before+amount
        bits=struct.unpack("<I",struct.pack("<f",after))[0]
        return struct.pack("<6I",1,index,current["bits"],bits,threshold["bits"],int(bool(active)))
    raise Unavailable("native_property_action_kind_unknown")
