"""Windows named-pipe client for the resident DLL, never remote-thread calls."""
import ctypes
import json
import os
import struct
import time
import threading
from ctypes import wintypes as w

from .backend import Stale, Unavailable
from .protocol import Rejected, canonical

MAGIC=0x4E525043


def decode_redirector_origin(raw):
    if raw==struct.pack('<I',3):return dict(status=0,reason='redirector_origin_unsupported')
    if len(raw)!=32+2048:raise Rejected('redirector_origin_size')
    abi,status,reason,reserved,process,stamp=struct.unpack_from('<4I2Q',raw)
    if abi!=1 or status>1 or reserved or reason>4 or status and reason:raise Rejected('redirector_origin_invalid')
    return dict(status=status,reason=reason,process_started=process,observed_ms=stamp,
            module=raw[32:].decode('utf-16-le').split('\0',1)[0])


class Operation(ctypes.Structure):
    _fields_=[("abi",ctypes.c_uint32),("kind",ctypes.c_uint32),("ticket",ctypes.c_uint64),
              ("actor_key",ctypes.c_uint64),("actor_epoch",ctypes.c_uint64),("item_revision",ctypes.c_uint64),
              ("deadline_ms",ctypes.c_uint64),("source_revision",ctypes.c_uint64),("source_key",ctypes.c_char*128),("payload_size",ctypes.c_uint32),
              ("payload",ctypes.c_ubyte*2048)]


class Snapshot(ctypes.Structure):
    _fields_=[("actor_key",ctypes.c_uint64),("actor_epoch",ctypes.c_uint64),("item_revision",ctypes.c_uint64),
              ("size",ctypes.c_uint32),("data",ctypes.c_ubyte*2048)]


class Receipt(ctypes.Structure):
    _fields_=[("ticket",ctypes.c_uint64),("status",ctypes.c_uint32),("native_slot",ctypes.c_uint32),("observed",Snapshot)]

class RawInvocation(ctypes.Structure):
    _fields_=[('ordinal',ctypes.c_uint64),('monotonic_ms',ctypes.c_uint64),('thread',ctypes.c_uint32),('kind',ctypes.c_uint32),
              ('stack_readable',ctypes.c_uint32),('reserved',ctypes.c_uint32),('args',ctypes.c_uint64*4),('stack',ctypes.c_uint64*8)]


class CallResult(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint64) for name in ('sequence','call_id','parent_id','return_ms','return_value','entry_rsp')]+[
        ('entry',RawInvocation)]+[(name,ctypes.c_uint32) for name in ('state','readable','depth','reason','input_before','input_after','status_before','status_after')]+[
        (name,ctypes.c_ubyte*size) for name,size in (('owner_before',64),('owner_after',64),('inventory_before',80),('inventory_after',80))]+[
        ('returned_entry_address',ctypes.c_uint64),('returned_entry',ctypes.c_ubyte*20),('returned_entry_readable',ctypes.c_uint32)]


class CaptureStatus(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','state','error','installed','tracking','pending','orphaned','dropped','abandoned','depth_overflow','quiet_attempts','quiet_rejections')]+[
        (name,ctypes.c_uint64) for name in ('completed_sequence','next_call_id','first_sequence','last_sequence')]


class RuntimeEvent(ctypes.Structure):
    _fields_=[('sequence',ctypes.c_uint64),('size',ctypes.c_uint32),('reserved',ctypes.c_uint32),('json',ctypes.c_ubyte*4096)]


class InventoryEvidence(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint64) for name in ('sequence','call_id','return_ms','checked_ms')]+[
        (name,ctypes.c_uint32) for name in ('thread','reason','input_handle','index','entry_handle','definition','quantity','reserved')]


class InventoryProviderStatus(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','count','creation_confirmed','ownership_confirmed')]+[
        (name,ctypes.c_uint64) for name in ('last_sequence','missing_results','phase_calls')]+[('records',InventoryEvidence*4)]


class LineageContext(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint64) for name in ('game_data','player_data','local_inventory','world','actor','item_manager')]+[
        ('readable',ctypes.c_uint32),('reserved',ctypes.c_uint32),('player_raw',ctypes.c_ubyte*128),('actor_raw',ctypes.c_ubyte*256)]


class LineageItem(ctypes.Structure):
    _fields_=[('address',ctypes.c_uint64),('readable',ctypes.c_uint32),('reserved',ctypes.c_uint32),('raw',ctypes.c_ubyte*0x108)]


class LineageRecord(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint64) for name in ('sequence','call_id','parent_id','return_ms','return_value','entry_rsp')]+[
        ('entry',RawInvocation)]+[(name,ctypes.c_uint32) for name in ('state','readable','depth','reason','input_before','input_after','source_before','source_after','status_before','status_after')]+[
        ('reserved',ctypes.c_uint32*2),('context_before',LineageContext),('context_after',LineageContext),
        ('item_before',LineageItem),('item_after',LineageItem),('source_item_before',LineageItem),('source_item_after',LineageItem),
        ('inventory_before',ctypes.c_ubyte*80),('inventory_after',ctypes.c_ubyte*80),('returned_entry',ctypes.c_ubyte*20),
        ('returned_entry_readable',ctypes.c_uint32),('returned_entry_address',ctypes.c_uint64)]


class RuntimePacket(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','origin','state','proofs')]+[
        (name,ctypes.c_uint64) for name in ('epoch','first_sequence','last_sequence','overwritten','uptime_ms','snapshot_at_ms')]+[
        ('snapshot_size',ctypes.c_uint32),('count',ctypes.c_uint32),('snapshot',ctypes.c_ubyte*32768),('events',RuntimeEvent*4)]

class CreationReceipt(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint64) for name in ('sequence','creation_id','native_version','current_version','occurred_ms','checked_ms','address','actor','domain_key','domain_revision')]+[
        (name,ctypes.c_uint32) for name in ('kind','handle','before_definition','definition','state','reason','mapped','reserved')]+[
        ('attachments',ctypes.c_int32*3),('padding',ctypes.c_uint32),('domain_uuid',ctypes.c_char*40)]

class CreationPacket(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','record_size','count','source_active')]+[
        (name,ctypes.c_uint64) for name in ('epoch','process_started','uptime_ms','phase_calls','first_sequence','last_sequence')]+[
        (name,ctypes.c_uint32) for name in ('rejected','capacity_lost','pending_claims','reserved')]+[('records',CreationReceipt*8)]

class CreationClaim(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint64) for name in ('epoch','process_started','creation_id','native_version','domain_key','domain_revision','expected_revision')]+[('domain_uuid',ctypes.c_char*40)]

class WeaponQuality(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('definition','base_definition','reinforce_row','rarity','base_rarity','status')]

class WeaponMetadata(ctypes.Structure):
    _fields_=[('status',ctypes.c_uint32),('custom_status',ctypes.c_uint32),('custom_id',ctypes.c_int32),
              ('base_definition',ctypes.c_uint32),('weapon',ctypes.c_ubyte*0x244),('custom',ctypes.c_ubyte*0x30)]

class CurrentItem(ctypes.Structure):
    _fields_=[('receipt',CreationReceipt),('quality',WeaponQuality),('metadata',WeaponMetadata),
              ('override_skill',ctypes.c_int32),('spells',ctypes.c_int32*2)]

class CurrentItems(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','count','next_index','done')]+[
        (name,ctypes.c_uint64) for name in ('process_started','epoch','read_ms')]+[('items',CurrentItem*8)]

class ProviderSources(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','profile_valid','phase_current','account_status')]+[
        (name,ctypes.c_uint64) for name in ('process_started','uptime_ms','steam_id','game_data','player_data','actor')]+[
        (name,ctypes.c_uint32) for name in ('game_mode','play_phase','session_status','reserved')]

class CreationQualityRecord(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint64) for name in ('sequence','creation_id','native_version','checked_ms')]+[('before',WeaponQuality),('after',WeaponQuality)]

class CreationSourcesPacket(ctypes.Structure):
    _fields_=[('source',ProviderSources)]+[(name,ctypes.c_uint64) for name in ('epoch','first_sequence','last_sequence','read_ms')]+[
        ('count',ctypes.c_uint32),('reserved',ctypes.c_uint32),('records',CreationQualityRecord*8)]

class LaunchOrigin(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','status','reason','config_size')]+[
        (name,ctypes.c_uint64) for name in ('process_started','observed_ms','caller_rva')]+[
        (name,ctypes.c_uint16*1024) for name in ('self_module','host_module','config_path','appdata')]+[('config',ctypes.c_ubyte*16384)]

class LifecycleEvent(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint64) for name in ('sequence','call_id','entry_ms','observed_ms','steam_id','actor')]+[
        (name,ctypes.c_uint32) for name in ('kind','source_kind','state','reason','mode_before','mode_after','phase_before','phase_after')]

class ActorSource(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','profile_valid','status','reason')]+[
        (name,ctypes.c_uint64) for name in ('read_ms','epoch','game_data','actor','controller','container','handles')]+[('controller_raw',ctypes.c_ubyte*56)]

class EquipmentSource(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','status','reason','hp_status')]+[
        (name,ctypes.c_uint64) for name in ('read_ms','actor_epoch','actor')]+[
        ('handles',ctypes.c_uint32*6),('selected',ctypes.c_uint32*2),('selected_slots',ctypes.c_uint32*2),
        ('flags',ctypes.c_ubyte*6),('padding',ctypes.c_ubyte*2),('hp',ctypes.c_int32),('max_hp',ctypes.c_int32)]


class ProductionItem(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint64) for name in ('key','revision','checked_ms','native_version')]+[
        (name,ctypes.c_uint32) for name in ('handle','definition','identity_cache')]+[('attachments',ctypes.c_int32*3)]


class ProductionStatus(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','enabled','ready','reason')]+[
        (name,ctypes.c_uint64) for name in ('process_started','actor_key','actor_epoch','read_ms','steam_id')]+[
        (name,ctypes.c_uint32) for name in ('proof_flags','legacy_removed','rows_used','row_capacity','item_count')]+[
        ('native_source',ctypes.c_int32),('reserved',ctypes.c_uint32*2),('items',ProductionItem*96),
        ('effects_size',ctypes.c_uint32),('effects_status',ctypes.c_uint32),('effects',ctypes.c_char*32768)]


class MarkerItem(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint64) for name in ('creation_id','native_version','domain_key','domain_revision')]+[
        ('handle',ctypes.c_uint32),('definition',ctypes.c_uint32),('custom_id',ctypes.c_int32),('attachments',ctypes.c_int32*3),('domain_uuid',ctypes.c_char*40)]

class ComboStatus(ctypes.Structure):
    _fields_=[(n,ctypes.c_uint32)for n in ('abi','enabled','ready','reason','stage','eligible','listener_mask','marker_mask')]+[
        (n,ctypes.c_uint64)for n in ('process_started','source_epoch','actor_key','actor_epoch','steam_id','read_ms','revision','counter_value')]+[
        ('marker_remaining',ctypes.c_float*3),('reserved',ctypes.c_uint32)]

class BacklashGroup(ctypes.Structure):
    _fields_=[('generation',ctypes.c_uint64),('expires_ms',ctypes.c_uint64),('state',ctypes.c_uint32),('reason',ctypes.c_uint32),('remaining',ctypes.c_float),('marker_id',ctypes.c_uint32)]

class BacklashStatus(ctypes.Structure):
    _fields_=[(n,ctypes.c_uint32)for n in ('abi','enabled','ready','reason','eligible_mask','known_mask','active_mask','reserved')]+[
        (n,ctypes.c_uint64)for n in ('process_started','source_epoch','actor_key','actor_epoch','steam_id','read_ms','revision','last_call_id')]+[('groups',BacklashGroup*3)]

class InventoryObservedItem(ctypes.Structure):
    _fields_=[('identity',MarkerItem),('address',ctypes.c_uint64),('native_item',ctypes.c_ubyte*0x108),
        ('inventory_entry',ctypes.c_ubyte*20),('reserved',ctypes.c_uint32)]

class InventoryObservationPacket(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32)for name in ('abi','valid','reason','count','next_index','done','total','reserved')]+[
        (name,ctypes.c_uint64)for name in ('process_started','creation_epoch','generation','read_ms','steam_id','actor','actor_epoch','item_manager','local_inventory')]+[
        ('items',InventoryObservedItem*8)]


class ExistingEquipmentItem(ctypes.Structure):
    _fields_=[('item',MarkerItem),('quality',WeaponQuality),('metadata',WeaponMetadata)]


class ExistingEquipment(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','valid','reason','reserved')]+[
        (name,ctypes.c_uint64) for name in ('process_started','steam_id','read_ms','creation_epoch')]+[
        ('equipment',EquipmentSource),('items',ExistingEquipmentItem*6)]


class MarkerEvent(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint64) for name in ('sequence','call_id','parent_id','entered_ms','returned_ms','actor_key','actor_epoch','steam_id','creation_epoch')]+[
        (name,ctypes.c_uint32) for name in ('thread','kind','state','equipment_valid')]+[('equipment',EquipmentSource),('items',MarkerItem*6)]


class MarkerPacket(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','enabled','listener_ready','semantic_ready','lost','count')]+[
        ('listener',ctypes.c_int32),('pulse',ctypes.c_int32)]+[
        (name,ctypes.c_uint64) for name in ('process_started','actor_key','actor_epoch','read_ms','first_sequence','last_sequence','acknowledged')]+[
        ('current_valid',ctypes.c_uint32),('reserved',ctypes.c_uint32),('current_equipment',EquipmentSource),('current_items',MarkerItem*6),('records',MarkerEvent*4)]

class AilmentValue(ctypes.Structure):
    _fields_=[('status',ctypes.c_uint32),('threshold',ctypes.c_int32),('remaining',ctypes.c_int32)]+[(n,ctypes.c_uint32)for n in ('active','immune','triggers')]

class AilmentSnapshot(ctypes.Structure):
    _fields_=[('uptime_ms',ctypes.c_uint64),('module',ctypes.c_uint64),('fp_status',ctypes.c_uint32),('fp',ctypes.c_int32),('values',AilmentValue*7)]

class FlaskEvent(ctypes.Structure):
    _fields_=[('context',MarkerEvent),('observation',AilmentSnapshot)]

class FlaskPacket(ctypes.Structure):
    _fields_=[(n,ctypes.c_uint32)for n in ('abi','enabled','ready','lost','count')]+[('reserved',ctypes.c_uint32*3)]+[
        (n,ctypes.c_uint64)for n in ('process_started','actor_key','actor_epoch','read_ms','first_sequence','last_sequence','acknowledged')]+[
        ('current',AilmentSnapshot),('records',FlaskEvent*4)]

class RuneProcEvent(ctypes.Structure):
    _fields_=[('context',MarkerEvent),('balance_status',ctypes.c_uint32),('balance',ctypes.c_int32)]+[
        (n,ctypes.c_uint64)for n in ('listener_node','marker_node','marker_row')]

class RuneProcPacket(ctypes.Structure):
    _fields_=[(n,ctypes.c_uint32)for n in ('abi','enabled','ready','lost','count','listener','marker','reserved')]+[
        (n,ctypes.c_uint64)for n in ('process_started','actor_key','actor_epoch','read_ms','first_sequence','last_sequence','acknowledged')]+[
        ('balance_status',ctypes.c_uint32),('balance',ctypes.c_int32),('records',RuneProcEvent*4)]

class GrowthEvent(ctypes.Structure):
    _fields_=[('context',MarkerEvent),('listener_node',ctypes.c_uint64),('listener_row',ctypes.c_uint64)]+[
        (n,ctypes.c_uint32)for n in ('route','successor_caller','growth_caller','origin_caller')]

class GrowthPacket(ctypes.Structure):
    _fields_=[(n,ctypes.c_uint32)for n in ('abi','enabled','ready','lost','count','listener','pulse','reserved')]+[
        (n,ctypes.c_uint64)for n in ('process_started','producer_key','actor_key','actor_epoch','read_ms','first_sequence','last_sequence','acknowledged')]+[
        ('records',GrowthEvent*4)]

class GraceCounterPacket(ctypes.Structure):
    _fields_=[(n,ctypes.c_uint32)for n in ('abi','available','readable','reason','active')]+[
        ('team_opened',ctypes.c_int32),('semantic_ready',ctypes.c_uint32),('reserved',ctypes.c_uint32)]+[
        (n,ctypes.c_uint64)for n in ('process_started','steam_id','actor_epoch','read_ms','provider_epoch','game_data_root','statistics_data','reserved2')]

class HudStatus(ctypes.Structure):
    _fields_=[(n,ctypes.c_uint32)for n in ('abi','enabled','ready','reason')]+[
        (n,ctypes.c_uint64)for n in ('process_started','actor_key','actor_epoch','steam_id','requested_revision','finished_revision','read_ms')]+[
        ('groups',ctypes.c_uint32*(35*4))]

class PickupObservation(ctypes.Structure):
    _fields_=[(n,ctypes.c_uint64)for n in ('sequence','scope_call_id','factory_call_id','entered_ms','returned_ms','steam_id','actor','actor_epoch')]+[
        (n,ctypes.c_uint32)for n in ('uid','new_handle','flags','descriptor_kind','caller_rva','reason')]+[
        ('entry',RawInvocation),('inventory_item',MarkerItem),('payload',ctypes.c_ubyte*72)]

class PickupObservationPacket(ctypes.Structure):
    _fields_=[(n,ctypes.c_uint32)for n in ('abi','enabled','lost','count','record_bytes','reserved')]+[
        (n,ctypes.c_uint64)for n in ('process_started','source_epoch','read_ms','first_sequence','last_sequence')]+[('records',PickupObservation*4)]

class TransferEvent(ctypes.Structure):
    _fields_=[(n,ctypes.c_uint64)for n in ('sequence','call_id','scope_id','occurred_ms','actor_key','actor_epoch','steam_id','creation_epoch')]+[
        (n,ctypes.c_uint32)for n in ('kind','uid','old_handle','new_handle')]+[('old_item',MarkerItem),('new_item',MarkerItem),('payload',ctypes.c_ubyte*72)]

class TransferPacket(ctypes.Structure):
    _fields_=[(n,ctypes.c_uint32)for n in ('abi','enabled','ready','lost','count','reserved')]+[
        (n,ctypes.c_uint64)for n in ('process_started','source_epoch','actor_key','actor_epoch','steam_id','read_ms','first_sequence','last_sequence','acknowledged')]+[('records',TransferEvent*4)]

def ailment_snapshot(value):
    from .properties import AILMENTS
    result={n:getattr(value,n)for n in ('uptime_ms','module','fp_status','fp')};result['ailments']={}
    if value.fp_status>1:raise Rejected('native_flask_fp_status_invalid')
    for name,v in zip(AILMENTS,value.values):
        if v.status>7 or v.active>1 or v.immune>1:raise Rejected('native_ailment_snapshot_invalid')
        result['ailments'][name]={'threshold':v.threshold if v.status&1 and v.threshold>0 else None,
            'remaining':v.remaining if v.status&1 else None,'triggers':v.triggers if v.status&1 else None,
            'active':bool(v.active)if v.status&2 else None,'immune':bool(v.immune)if v.status&4 else None}
    return result


def marker_equipment(value):
    return {name:(list(getattr(value,name)) if name in ('handles','selected','selected_slots','flags') else getattr(value,name))
        for name,_ in EquipmentSource._fields_ if name not in ('abi','padding')}


def marker_item(value):
    return {name:(list(value.attachments) if name=='attachments' else value.domain_uuid.decode('ascii') if name=='domain_uuid' else getattr(value,name)) for name,_ in MarkerItem._fields_}

class EffectPoint(ctypes.Structure):
    _fields_=[(k,ctypes.c_uint32) for k in ('status','local_actor','hp_status','reserved')]+[
        (k,ctypes.c_uint64) for k in ('actor','container','node','row','loaded_row','lookup_out')]+[
        (k,ctypes.c_int32) for k in ('effect_id','source','hp','max_hp')]+[
        (k,ctypes.c_uint32) for k in ('node_flags','node_hp_bits','node_physical_bits','loaded_hp_bits','loaded_physical_bits','lookup_id','lookup_format','matches')]

class EffectTrace(ctypes.Structure):
    _fields_=[(k,ctypes.c_uint64) for k in ('sequence','call_id','parent_id','entered_ms','returned_ms','caller','return_value')]+[
        (k,ctypes.c_uint32) for k in ('kind','thread','state','observed_phase','return_f32_bits','reserved')]+[
        ('before',EffectPoint),('after',EffectPoint)]

class EffectPacket(ctypes.Structure):
    _fields_=[(k,ctypes.c_uint32) for k in ('abi','record_size','count','active')]+[
        (k,ctypes.c_uint64) for k in ('epoch','process_started','read_ms','first_sequence','last_sequence')]+[
        ('lost',ctypes.c_uint32),('reserved',ctypes.c_uint32),('records',EffectTrace*8)]

class EffectHeader(ctypes.Structure):
    _fields_=EffectPacket._fields_[:-1]

class SchedulerDiagnostic(ctypes.Structure):
    _fields_=[(k,ctypes.c_uint32) for k in ('abi','reason','accepted','last_result')]+[
        (k,ctypes.c_uint64) for k in ('polls','first_ms','last_ms')]+[
        (k,ctypes.c_uint32) for k in ('phase','record_phase','name_matches','manager_present','runtime_present','runtime_token')]

class ItemObjectStatus(ctypes.Structure):
    _fields_=[('abi',ctypes.c_uint32),('active',ctypes.c_uint32)]+[(k,ctypes.c_uint64) for k in ('constructed','destroyed','failed')]

class CreationStream(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','item_capacity','history_capacity','active_items')]+[
        (name,ctypes.c_uint64) for name in ('process_started','epoch','first_sequence','last_sequence','acknowledged','retired_through','fresh_call_id','fresh_floor')]+[
        ('capacity_lost',ctypes.c_uint32),('reserved',ctypes.c_uint32)]

class LifecyclePacket(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('abi','count','source_enabled','tracking')]+[
        (name,ctypes.c_uint64) for name in ('epoch','process_started','read_ms','first_sequence','last_sequence','steam_id')]+[
        (name,ctypes.c_uint32) for name in ('source_lost','current_readable','current_mode','current_phase')]+[('events',LifecycleEvent*8)]


def raw_invocation(value):
    result = {'ordinal':value.ordinal,'monotonic_ms':value.monotonic_ms,'thread':value.thread,'kind':value.kind,
            'args':list(value.args),'stack':list(value.stack) if value.stack_readable else None,'verified_semantics':False}
    if value.kind in (29,30):
        result['caller_rva'] = value.reserved or None
    return result


class EntryObservation(ctypes.Structure):
    _fields_=[("ordinal",ctypes.c_uint64),("monotonic_ms",ctypes.c_uint64),("controller",ctypes.c_uint64),
              ("actor",ctypes.c_uint64),("container",ctypes.c_uint64),("thread",ctypes.c_uint32),
              ("slot",ctypes.c_uint32),("item_handle",ctypes.c_uint32),("flag",ctypes.c_uint32),("readable",ctypes.c_uint32)]


class SchedulerObservation(ctypes.Structure):
    _fields_=[("invocations",ctypes.c_uint64),("first_uptime_ms",ctypes.c_uint64),("last_uptime_ms",ctypes.c_uint64),
              ("thread",ctypes.c_uint32),("phase",ctypes.c_uint32),("observed_group",ctypes.c_uint32),("group_matches",ctypes.c_uint32),
              ("thread_changes",ctypes.c_uint32),("admitted",ctypes.c_uint32),("canceled",ctypes.c_uint32),("error",ctypes.c_uint32),("task_data",ctypes.c_ubyte*48)]


class BootstrapObservation(ctypes.Structure):
    _fields_=[("state",ctypes.c_uint32),("error",ctypes.c_uint32),("process_started",ctypes.c_uint64),("scheduler",SchedulerObservation)]


class PropertyValue(ctypes.Structure):
    _fields_=[("status",ctypes.c_uint32),("bits",ctypes.c_uint32),("format",ctypes.c_uint32)]


class PropertySnapshot(ctypes.Structure):
    _fields_=[("actor",ctypes.c_uint64),("epoch",ctypes.c_uint64),("uptime_ms",ctypes.c_uint64),("values",PropertyValue*37)]


class PipeClient:
    def uptime_ms(self):return int(self.k.GetTickCount64())

    def __init__(self,name,*,expected_server_pid,timeout_ms=1000):
        if os.name!="nt" or not name.startswith(("\\\\.\\pipe\\Nightembers-","\\\\.\\pipe\\LOCAL\\Nightembers-")):
            raise Unavailable("native_pipe_requires_windows_and_named_nightembers_host")
        self.k=ctypes.WinDLL("kernel32",use_last_error=True)
        self.k.WaitNamedPipeW.argtypes=[w.LPCWSTR,w.DWORD];self.k.WaitNamedPipeW.restype=w.BOOL
        self.k.CreateFileW.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD,ctypes.c_void_p,w.DWORD,w.DWORD,w.HANDLE];self.k.CreateFileW.restype=w.HANDLE
        self.k.CloseHandle.argtypes=[w.HANDLE];self.k.CloseHandle.restype=w.BOOL
        self.k.GetNamedPipeServerProcessId.argtypes=[w.HANDLE,ctypes.POINTER(w.ULONG)];self.k.GetNamedPipeServerProcessId.restype=w.BOOL
        self.k.PeekNamedPipe.argtypes=[w.HANDLE,ctypes.c_void_p,w.DWORD,ctypes.POINTER(w.DWORD),ctypes.POINTER(w.DWORD),ctypes.POINTER(w.DWORD)];self.k.PeekNamedPipe.restype=w.BOOL
        self.k.GetTickCount64.restype=ctypes.c_uint64
        for method in ("ReadFile","WriteFile"):
            fn=getattr(self.k,method);fn.argtypes=[w.HANDLE,ctypes.c_void_p,w.DWORD,ctypes.POINTER(w.DWORD),ctypes.c_void_p];fn.restype=w.BOOL
        self.handle=None;self.request=0;self.io_timeout=timeout_ms/1000;self.lock=threading.Lock()
        deadline=time.monotonic()+timeout_ms/1000
        while not self.k.WaitNamedPipeW(name,max(1,int((deadline-time.monotonic())*1000))):
            error=ctypes.get_last_error()
            if time.monotonic()>=deadline:raise Unavailable("resident_native_pipe_not_available:winerror="+str(error))
            time.sleep(.01)
        self.handle=self.k.CreateFileW(name,0xC0000000,0,None,3,0,None)
        if self.handle==ctypes.c_void_p(-1).value:
            error=ctypes.get_last_error();self.handle=None;raise Unavailable("resident_native_pipe_open_failed:winerror="+str(error))
        pid=w.ULONG()
        if not self.k.GetNamedPipeServerProcessId(self.handle,ctypes.byref(pid)) or pid.value!=expected_server_pid:
            self.close();raise Rejected("native_pipe_server_process_mismatch")

    def _write(self,data):
        position=0
        while position<len(data):
            buf=ctypes.create_string_buffer(data[position:]);done=w.DWORD()
            if not self.k.WriteFile(self.handle,buf,len(data)-position,ctypes.byref(done),None) or not done.value:
                raise OSError(ctypes.get_last_error(),"native_pipe_write_failed")
            position+=done.value

    def _read(self,size):
        data=bytearray();deadline=time.monotonic()+self.io_timeout
        while len(data)<size:
            available=w.DWORD()
            if not self.k.PeekNamedPipe(self.handle,None,0,None,ctypes.byref(available),None):raise OSError(ctypes.get_last_error(),"native_pipe_disconnected")
            if not available.value:
                if time.monotonic()>=deadline:
                    self.close();raise TimeoutError("native_pipe_response_deadline_exceeded")
                time.sleep(.005);continue
            count=min(size-len(data),available.value);buf=ctypes.create_string_buffer(count);done=w.DWORD()
            if not self.k.ReadFile(self.handle,buf,count,ctypes.byref(done),None) or not done.value:
                raise OSError(ctypes.get_last_error(),"native_pipe_closed_or_read_failed")
            data.extend(buf.raw[:done.value])
        return bytes(data)

    def call(self,command,body=b""):
        if len(body)>ctypes.sizeof(Operation):
            raise Rejected("native_pipe_frame_too_large")
        with self.lock:
            self.request+=1
            self._write(struct.pack("<4IQ",MAGIC,1,command,len(body),self.request)+body)
            magic,version,actual,size,request=struct.unpack("<4IQ",self._read(24))
            if (magic,version,actual,request)!=(MAGIC,1,command,self.request) or size>1024*1024:
                raise Rejected("native_pipe_response_mismatch")
            return self._read(size)

    def info(self):
        abi,proofs,operation_size,receipt_size=struct.unpack("<4I",self.call(1))
        if abi!=1 or operation_size!=ctypes.sizeof(Operation) or receipt_size!=ctypes.sizeof(Receipt):
            raise Rejected("native_struct_abi_mismatch")
        return {"abi":abi,"proof_flags":proofs,"operation_size":operation_size,"receipt_size":receipt_size}

    def submit(self,operation):return struct.unpack("<I",self.call(2,bytes(operation)))[0]
    def cancel_ticket(self,ticket):return struct.unpack("<I",self.call(8,struct.pack("<Q",ticket)))[0]

    def fence(self,actor,epoch,source,revision):
        encoded=source.encode("utf-8")
        if len(encoded)>127:raise Rejected("native_source_key_too_long")
        return struct.unpack("<I",self.call(5,struct.pack("<3Q128s",actor,epoch,revision,encoded)))[0]

    def poll(self,ticket):
        data=self.call(3,struct.pack("<Q",ticket))
        if len(data)!=ctypes.sizeof(Receipt):raise Rejected("native_receipt_size_mismatch")
        value=Receipt.from_buffer_copy(data)
        if value.ticket!=ticket or value.observed.size>2048:raise Rejected("native_receipt_identity_mismatch")
        return value

    def observations(self,after=0):
        raw=self.call(4,struct.pack("<Q",after));size=ctypes.sizeof(EntryObservation)
        if len(raw)%size:raise Rejected("native_observation_size_mismatch")
        return [{name:getattr(value,name) for name,_type in EntryObservation._fields_}
                for value in (EntryObservation.from_buffer_copy(raw[i:i+size]) for i in range(0,len(raw),size))]

    def bootstrap(self):
        raw=self.call(6)
        if len(raw)!=ctypes.sizeof(BootstrapObservation):raise Rejected("native_bootstrap_abi_mismatch")
        value=BootstrapObservation.from_buffer_copy(raw)
        scheduler={key:getattr(value.scheduler,key) for key,_ in SchedulerObservation._fields_ if key!="task_data"}
        scheduler["task_data_hex"]=bytes(value.scheduler.task_data).hex()
        return {"state":value.state,"error":value.error,"process_started":value.process_started,"scheduler":scheduler}

    def invocations(self,after=0):
        raw=self.call(9,struct.pack('<Q',after));size=ctypes.sizeof(RawInvocation)
        if len(raw)%size or len(raw)>256*size:raise Rejected('native_invocation_abi_mismatch')
        result=[]
        for offset in range(0,len(raw),size):
            value=RawInvocation.from_buffer_copy(raw[offset:offset+size])
            result.append(raw_invocation(value))
        return result

    def capture_status(self):
        raw=self.call(12)
        if raw==struct.pack('<I',3):raise Rejected('native_paired_capture_unsupported')
        if len(raw)!=ctypes.sizeof(CaptureStatus):raise Rejected('native_capture_status_abi_mismatch')
        value=CaptureStatus.from_buffer_copy(raw)
        if value.abi!=1:raise Rejected('native_capture_status_abi_mismatch')
        return {name:getattr(value,name) for name,_ in CaptureStatus._fields_}

    def stop_capture(self):
        """Explicit request and one guarded attempt; poll status for completion."""
        raw=self.call(11)
        if len(raw)!=4:raise Rejected('native_capture_stop_abi_mismatch')
        return struct.unpack('<I',raw)[0]

    def runtime_packet(self,after=0):
        raw=self.call(13,struct.pack('<Q',after))
        if raw==struct.pack('<I',3):raise Unavailable('resident_semantic_provider_unsupported')
        if len(raw)!=ctypes.sizeof(RuntimePacket):raise Rejected('native_runtime_packet_abi_mismatch')
        data=RuntimePacket.from_buffer_copy(raw)
        if data.abi!=1 or data.count>4 or data.snapshot_size>32768:raise Rejected('native_runtime_packet_abi_mismatch')
        def decode(buffer,size):
            value=json.loads(bytes(buffer[:size]).decode('utf-8'))
            if not isinstance(value,dict):raise Rejected('native_runtime_object_required')
            canonical(value);return value
        result={name:getattr(data,name) for name in ('origin','state','proofs','epoch','first_sequence','last_sequence','overwritten','uptime_ms','snapshot_at_ms')}
        result['snapshot']=decode(data.snapshot,data.snapshot_size) if data.snapshot_size else None
        result['events']=[];previous=after
        for value in data.events[:data.count]:
            if value.reserved or not 0<value.size<=4096 or value.sequence<=previous:raise Rejected('native_runtime_event_frame_invalid')
            result['events'].append({'sequence':value.sequence,'event':decode(value.json,value.size)});previous=value.sequence
        return result

    def stop_runtime(self):return struct.unpack('<I',self.call(14))[0]

    def production_status(self):
        raw=self.call(30)
        if raw==struct.pack('<I',3):return {'enabled':False,'ready':False,'reason':0}
        if len(raw)!=ctypes.sizeof(ProductionStatus):raise Rejected('native_production_status_abi_mismatch')
        data=ProductionStatus.from_buffer_copy(raw)
        if (data.abi!=1 or data.enabled>1 or data.ready>1 or data.reason>13 or any(data.reserved) or
            data.item_count>96 or data.effects_size>=32768 or data.rows_used>data.row_capacity):
            raise Rejected('native_production_status_invalid')
        result={name:getattr(data,name) for name,_ in ProductionStatus._fields_ if name not in ('abi','reserved','items','effects','effects_size')}
        result['items']=[]
        for item in data.items[:data.item_count]:
            if not item.key or not item.revision or item.identity_cache>1:raise Rejected('native_production_item_invalid')
            result['items'].append({name:(list(item.attachments) if name=='attachments' else getattr(item,name)) for name,_ in ProductionItem._fields_})
        if len({item['key'] for item in result['items']})!=len(result['items']):raise Rejected('native_production_items_duplicate_key')
        result['active_effects']=None
        if data.effects_status==1:
            effects=json.loads(bytes(data.effects[:data.effects_size]).decode('utf-8'))
            if not isinstance(effects,list):raise Rejected('native_production_effects_invalid')
            canonical(effects);result['active_effects']=effects
        return result

    def production_agree(self,*,process_started,actor_epoch,actor_key,steam_id):
        values=(process_started,actor_epoch,actor_key,steam_id)
        if any(type(value) is not int or not 0<value<2**64 for value in values):raise Rejected('native_production_journal_claim_invalid')
        raw=self.call(31,struct.pack('<4Q',*values))
        if len(raw)!=4:raise Rejected('native_production_journal_ack_invalid')
        return struct.unpack('<I',raw)[0]

    def marker_packet(self,after=0):
        raw=self.call(32,struct.pack('<Q',after))
        if raw==struct.pack('<I',3):return {'enabled':False,'semantic_ready':False,'records':[]}
        if len(raw)!=ctypes.sizeof(MarkerPacket):raise Rejected('native_marker_packet_abi_mismatch')
        data=MarkerPacket.from_buffer_copy(raw)
        if data.abi!=1 or data.reserved or data.count>4 or any(getattr(data,k)>1 for k in ('enabled','listener_ready','semantic_ready','lost','current_valid')):
            raise Rejected('native_marker_packet_invalid')
        if data.first_sequence!=data.acknowledged+1 or data.acknowledged>data.last_sequence:raise Rejected('native_marker_range_invalid')
        result={name:getattr(data,name) for name,_ in MarkerPacket._fields_ if name not in ('abi','reserved','count','records','current_equipment','current_items')}
        result['current_equipment']=marker_equipment(data.current_equipment);result['current_items']=[marker_item(item) for item in data.current_items]
        result['records']=[];previous=max(after,data.acknowledged)
        for event in data.records[:data.count]:
            if event.sequence!=previous+1 or event.sequence>data.last_sequence or event.equipment_valid>1 or event.kind!=22 or not event.call_id:
                raise Rejected('native_marker_event_invalid')
            value={name:getattr(event,name) for name,_ in MarkerEvent._fields_ if name not in ('equipment','items')}
            value['equipment']=marker_equipment(event.equipment);value['items']=[marker_item(item) for item in event.items]
            result['records'].append(value);previous=event.sequence
        return result

    def team_observation(self):
        from .team_observations import decode
        return decode(self.call(52,b''))

    def grace_counter(self):
        raw=self.call(51,b'')
        if raw==struct.pack('<I',3):return dict(available=False,readable=False,active=False,semantic_ready=False,team_opened=None,raw_team_opened=None,reason='native_grace_counter_unsupported',observation_only=True)
        if len(raw)!=ctypes.sizeof(GraceCounterPacket):raise Rejected('native_grace_counter_packet_abi_mismatch')
        p=GraceCounterPacket.from_buffer_copy(raw)
        if (p.abi!=1 or p.reserved or p.reserved2 or p.semantic_ready or any(getattr(p,k)>1 for k in ('available','readable','active')) or
            p.reason>9 or p.readable and (not p.available or p.team_opened<0 or not all(getattr(p,k)for k in
                ('process_started','steam_id','actor_epoch','read_ms','provider_epoch','game_data_root','statistics_data')))):
            raise Rejected('native_grace_counter_packet_invalid')
        result={n:getattr(p,n)for n,_ in GraceCounterPacket._fields_ if n not in ('abi','reserved','reserved2','team_opened')}
        result.update(semantic_ready=False,observation_only=True,raw_team_opened=p.team_opened if p.readable else None,
            team_opened=p.team_opened if p.readable and p.active else None)
        return result

    def growth_packet(self,after=0):
        raw=self.call(50,struct.pack('<Q',after))
        if raw==struct.pack('<I',3):return {'enabled':False,'ready':False,'records':[]}
        if len(raw)!=ctypes.sizeof(GrowthPacket):raise Rejected('native_growth_packet_abi_mismatch')
        p=GrowthPacket.from_buffer_copy(raw)
        if p.abi!=1 or p.reserved or p.count>4 or any(getattr(p,k)>1 for k in ('enabled','ready','lost')):
            raise Rejected('native_growth_packet_invalid')
        if p.first_sequence!=p.acknowledged+1 or p.acknowledged>p.last_sequence or p.enabled and not p.producer_key:
            raise Rejected('native_growth_range_invalid')
        result={n:getattr(p,n)for n,_ in GrowthPacket._fields_ if n not in ('abi','reserved','count','records')};result['records']=[];previous=max(after,p.acknowledged)
        for raw_event in p.records[:p.count]:
            e=raw_event.context
            direct=(e.kind==22 and e.state==1 and raw_event.successor_caller==0x50a1c2 and
                    raw_event.growth_caller==0x668467 and
                    (raw_event.route,raw_event.origin_caller) in ((1,0x3de805),(2,0x51dc10),(3,0),(4,0)))
            observed=(raw_event.route==5 and not (e.kind or e.state or e.parent_id or raw_event.successor_caller or
                    raw_event.growth_caller or raw_event.origin_caller) and e.entered_ms==e.returned_ms and
                    e.call_id==((1<<62)|e.returned_ms) and e.creation_epoch and e.equipment.actor_epoch==p.actor_epoch)
            if (e.sequence!=previous+1 or e.sequence>p.last_sequence or not e.call_id or e.equipment_valid!=1 or
                (e.actor_key,e.actor_epoch)!=(p.actor_key,p.actor_epoch) or e.returned_ms<e.entered_ms or
                not raw_event.listener_node or not raw_event.listener_row or not (direct or observed)):
                raise Rejected('native_growth_event_invalid')
            event={n:getattr(e,n)for n,_ in MarkerEvent._fields_ if n not in ('equipment','items')}
            event.update(equipment=marker_equipment(e.equipment),items=[marker_item(i)for i in e.items])
            event.update({n:getattr(raw_event,n)for n in ('listener_node','listener_row','route','successor_caller','growth_caller','origin_caller')})
            result['records'].append(event);previous=e.sequence
        return result

    def growth_acknowledge(self,*,process_started,producer_key,actor_epoch,expected_ack,consumed):
        raw=self.call(50,struct.pack('<5Q',process_started,producer_key,actor_epoch,expected_ack,consumed))
        if len(raw)!=4:raise Rejected('native_growth_ack_abi_mismatch')
        return struct.unpack('<I',raw)[0]

    def rune_proc_packet(self,after=0):
        raw=self.call(49,struct.pack('<Q',after))
        if raw==struct.pack('<I',3):return {'enabled':False,'ready':False,'records':[]}
        if len(raw)!=ctypes.sizeof(RuneProcPacket):raise Rejected('native_rune_proc_packet_abi_mismatch')
        data=RuneProcPacket.from_buffer_copy(raw)
        if data.abi!=1 or data.reserved or data.count>4 or any(getattr(data,k)>1 for k in ('enabled','ready','lost','balance_status')):
            raise Rejected('native_rune_proc_packet_invalid')
        if data.first_sequence!=data.acknowledged+1 or data.acknowledged>data.last_sequence or data.balance_status and not 0<=data.balance<=999999999:
            raise Rejected('native_rune_proc_range_invalid')
        if data.enabled and (data.listener,data.marker)!=(9600206,9600207):raise Rejected('native_rune_proc_ids_invalid')
        result={n:getattr(data,n)for n,_ in RuneProcPacket._fields_ if n not in ('abi','count','reserved','records')};result['records']=[];previous=max(after,data.acknowledged)
        for raw_event in data.records[:data.count]:
            e=raw_event.context
            if (e.sequence!=previous+1 or e.sequence>data.last_sequence or not e.call_id or e.equipment_valid!=1 or e.kind!=22 or e.state!=1 or
                raw_event.balance_status!=1 or not 0<=raw_event.balance<=999999999 or not raw_event.listener_node or not raw_event.marker_node or not raw_event.marker_row or
                (e.actor_key,e.actor_epoch)!=(data.actor_key,data.actor_epoch) or e.returned_ms<e.entered_ms):
                raise Rejected('native_rune_proc_event_invalid')
            event={n:getattr(e,n)for n,_ in MarkerEvent._fields_ if n not in ('equipment','items')}
            event.update(equipment=marker_equipment(e.equipment),items=[marker_item(i)for i in e.items])
            event.update({n:getattr(raw_event,n)for n in ('balance_status','balance','listener_node','marker_node','marker_row')})
            result['records'].append(event);previous=e.sequence
        return result

    def rune_proc_acknowledge(self,*,process_started,actor_epoch,expected_ack,consumed):
        raw=self.call(49,struct.pack('<4Q',process_started,actor_epoch,expected_ack,consumed))
        if len(raw)!=4:raise Rejected('native_rune_proc_ack_abi_mismatch')
        return struct.unpack('<I',raw)[0]

    def flask_packet(self,after=0):
        raw=self.call(39,struct.pack('<Q',after))
        if raw==struct.pack('<I',3):return {'enabled':False,'ready':False,'records':[]}
        if len(raw)!=ctypes.sizeof(FlaskPacket):raise Rejected('native_flask_packet_abi_mismatch')
        data=FlaskPacket.from_buffer_copy(raw)
        if data.abi!=1 or any(data.reserved) or data.count>4 or any(getattr(data,k)>1 for k in ('enabled','ready','lost')):
            raise Rejected('native_flask_packet_invalid')
        if data.first_sequence!=data.acknowledged+1 or data.acknowledged>data.last_sequence:raise Rejected('native_flask_range_invalid')
        result={n:getattr(data,n)for n in ('enabled','ready','lost','process_started','actor_key','actor_epoch','read_ms','first_sequence','last_sequence','acknowledged')}
        result['current']=ailment_snapshot(data.current);result['records']=[];previous=max(after,data.acknowledged)
        for raw_event in data.records[:data.count]:
            e=raw_event.context
            if e.sequence!=previous+1 or e.sequence>data.last_sequence or e.equipment_valid>1 or e.kind not in (22,31) or e.state!=1:
                raise Rejected('native_flask_event_invalid')
            event={n:getattr(e,n)for n,_ in MarkerEvent._fields_ if n not in ('equipment','items')}
            event.update(equipment=marker_equipment(e.equipment),items=[marker_item(v)for v in e.items],observation=ailment_snapshot(raw_event.observation))
            result['records'].append(event);previous=e.sequence
        return result

    def hud_status(self):
        raw=self.call(42)
        if raw==struct.pack('<I',3):return {'enabled':False,'ready':False}
        if len(raw)!=632:raise Rejected('native_hud_status_abi_mismatch')
        data=HudStatus.from_buffer_copy(raw)
        if data.abi!=1 or data.enabled>1 or data.ready>1:raise Rejected('native_hud_status_invalid')
        result={n:getattr(data,n)for n,_ in HudStatus._fields_ if n not in ('abi','groups')};result['groups']=[]
        for i in range(35):
            count,effect,absent,reason=data.groups[i*4:i*4+4]
            effect=ctypes.c_int32(effect).value
            if absent>1 or reason>5:raise Rejected('native_hud_group_status_invalid')
            result['groups'].append(dict(count=count,effect=effect,ordinary_absent=bool(absent),reason=reason))
        return result

    def pickup_acknowledge(self,process_started,source_epoch,expected_ack,consumed):
        raw=self.call(58,struct.pack('<4Q',process_started,source_epoch,expected_ack,consumed))
        if len(raw)!=4:raise Rejected('native_pickup_ack_size')
        return struct.unpack('<I',raw)[0]


    def creation_skill(self,*,process_started,epoch,creation_id,native_version,handle,definition):
        raw=self.call(59,struct.pack('<4Q2I',process_started,epoch,creation_id,native_version,handle,definition))
        if len(raw)!=8:raise Rejected('native_creation_skill_size')
        status,skill=struct.unpack('<Ii',raw)
        if status!=1:raise Unavailable('native_creation_skill_not_current')
        if skill < -1:raise Rejected('native_creation_skill_invalid')
        return skill


    def pickup_observations(self,after=0):
        raw=self.call(45,struct.pack('<Q',after))
        if raw==struct.pack('<I',3):return {'enabled':False,'records':[],'canonical_events':False}
        if len(raw)!=1600:raise Rejected('native_pickup_observation_size')
        data=PickupObservationPacket.from_buffer_copy(raw)
        if data.abi!=1 or data.record_bytes!=384 or data.reserved or data.enabled>1 or data.lost>1 or data.count>4:
            raise Rejected('native_pickup_observation_abi')
        result={n:getattr(data,n)for n in ('enabled','lost','process_started','source_epoch','read_ms','first_sequence','last_sequence')}
        result.update(records=[],canonical_events=False,provenance_verified=False);previous=max(after,data.first_sequence-1)
        for v in data.records[:data.count]:
            if v.sequence!=previous+1 or v.sequence>data.last_sequence or not v.uid or v.flags&~31 or v.reason>2 or(v.reason==0 and v.flags!=31):
                raise Rejected('native_pickup_observation_record')
            event={n:getattr(v,n)for n,_ in PickupObservation._fields_ if n not in ('entry','inventory_item','payload')}
            event.update(entry=raw_invocation(v.entry),inventory_item=marker_item(v.inventory_item),payload_hex=bytes(v.payload).hex(),
                native_inventory_current=bool(v.flags&4),canonical_event=None,source_classification='unverified-native-pickup')
            result['records'].append(event);previous=v.sequence
        return result

    def transfer_packet(self,after=0):
        raw=self.call(43,struct.pack('<Q',after))
        if raw==struct.pack('<I',3):return {'enabled':False,'ready':False,'records':[]}
        if len(raw)!=1472:raise Rejected('native_transfer_packet_abi_mismatch')
        data=TransferPacket.from_buffer_copy(raw)
        if data.abi!=1 or data.reserved or data.count>4 or any(getattr(data,n)>1 for n in ('enabled','ready','lost'))or data.first_sequence!=data.acknowledged+1 or data.acknowledged>data.last_sequence:
            raise Rejected('native_transfer_packet_invalid')
        result={n:getattr(data,n)for n,_ in TransferPacket._fields_ if n not in ('abi','reserved','count','records')};result['records']=[];previous=max(after,data.acknowledged)
        for v in data.records[:data.count]:
            if v.sequence!=previous+1 or v.sequence>data.last_sequence or v.kind not in(1,2)or not v.uid:raise Rejected('native_transfer_event_invalid')
            item={n:getattr(v,n)for n,_ in TransferEvent._fields_ if n not in ('old_item','new_item','payload')}
            item.update(old_item=marker_item(v.old_item),new_item=marker_item(v.new_item),payload_hex=bytes(v.payload).hex());result['records'].append(item);previous=v.sequence
        return result

    def transfer_acknowledge(self,*,process_started,source_epoch,actor_epoch,expected_ack,consumed):
        raw=self.call(44,struct.pack('<5Q',process_started,source_epoch,actor_epoch,expected_ack,consumed))
        if len(raw)!=4:raise Rejected('native_transfer_ack_abi_mismatch')
        return struct.unpack('<I',raw)[0]

    def hud_request(self,request):
        ids=request['effects']
        if len(ids)!=35 or any(type(v)is not int for v in ids):raise Rejected('native_hud_request_invalid')
        raw=self.call(41,struct.pack('<2I6Q36i',1,0,*(request[k]for k in ('process_started','actor_key','actor_epoch','steam_id','revision','observed_ms')),*ids,0))
        if len(raw)!=4:raise Rejected('native_hud_request_ack_invalid')
        return struct.unpack('<I',raw)[0]

    def flask_acknowledge(self,*,process_started,actor_epoch,expected_ack,consumed):
        raw=self.call(40,struct.pack('<4Q',process_started,actor_epoch,expected_ack,consumed))
        if len(raw)!=4:raise Rejected('native_flask_ack_abi_mismatch')
        return struct.unpack('<I',raw)[0]

    def existing_equipment(self):
        raw=self.call(34)
        if raw==struct.pack('<I',3):return {'valid':False,'reason':'resident_existing_equipment_unsupported'}
        if len(raw)!=ctypes.sizeof(ExistingEquipment):raise Rejected('native_existing_equipment_abi_mismatch')
        data=ExistingEquipment.from_buffer_copy(raw)
        if data.abi!=1 or data.valid>1 or data.reserved or data.reason>4:raise Rejected('native_existing_equipment_header_invalid')
        result={name:getattr(data,name) for name,_ in ExistingEquipment._fields_ if name not in ('abi','reserved','equipment','items')}
        result['equipment']=marker_equipment(data.equipment);result['items']=[]
        for index,value in enumerate(data.items):
            if data.valid and value.item.handle!=data.equipment.handles[index]:raise Rejected('native_existing_equipment_handle_mismatch')
            m=value.metadata;q=value.quality
            if m.status>1 or m.custom_status>1 or q.status>1:raise Rejected('native_existing_equipment_metadata_invalid')
            result['items'].append({'receipt':marker_item(value.item),'quality':{name:getattr(q,name) for name,_ in WeaponQuality._fields_},
                'metadata':{name:getattr(m,name) for name in ('status','custom_status','custom_id','base_definition')}|
                    {'weapon_hex':bytes(m.weapon).hex(),'custom_hex':bytes(m.custom).hex()}})
        result['provenance']='current_owned_inventory; not an acquisition receipt or UUID authority'
        return result

    def inventory_observations(self):
        generation=cursor=0;result=None;records=[]
        for _ in range(33):
            raw=self.call(46,struct.pack('<QII',generation,cursor,0))
            if len(raw)==4:raise Unavailable('native_inventory_observation_unavailable:'+str(struct.unpack('<I',raw)[0]))
            if len(raw)!=ctypes.sizeof(InventoryObservationPacket):raise Rejected('native_inventory_observation_size')
            p=InventoryObservationPacket.from_buffer_copy(raw)
            if p.abi!=1 or p.valid>1 or p.reason>4 or p.count>8 or p.total>256 or p.done>1 or p.reserved or not p.generation or p.next_index!=cursor+p.count or p.next_index>p.total:
                raise Rejected('native_inventory_observation_header')
            header={name:getattr(p,name)for name,_ in InventoryObservationPacket._fields_ if name not in ('abi','items','reserved','count','next_index','done')}
            if result is not None and header!=result:raise Stale('native_inventory_observation_changed')
            result=header;generation=p.generation
            for value in p.items[:p.count]:
                item=marker_item(value.identity);native=bytes(value.native_item);entry=bytes(value.inventory_entry)
                if value.reserved or struct.unpack_from('<II',native,8)!=(item['handle'],item['definition'])or struct.unpack_from('<III',entry)!=(item['handle'],item['definition'],1):
                    raise Rejected('native_inventory_observation_item')
                records.append(dict(receipt=item,address=value.address,native_item_hex=native.hex(),inventory_entry_hex=entry.hex()))
            cursor=p.next_index
            if p.done:
                if cursor!=p.total or len({v['receipt']['handle']for v in records})!=len(records):raise Rejected('native_inventory_observation_inventory')
                return dict(result,items=records,provenance='current native owned weapon inventory; raw object bytes are not a saved-game identity')
            if not p.count:raise Unavailable('native_inventory_observation_gap')
        raise Unavailable('native_inventory_observation_backlog')

    def backlash_status(self):
        raw=self.call(48)
        if len(raw)==4:return dict(enabled=False,ready=False,reason='resident_backlash_source_unsupported')
        if len(raw)!=ctypes.sizeof(BacklashStatus):raise Rejected('native_backlash_packet_size')
        p=BacklashStatus.from_buffer_copy(raw)
        if p.abi!=1 or p.enabled>1 or p.ready>1 or p.eligible_mask>7 or p.known_mask>7 or p.active_mask>7 or p.reserved or any(g.state>2 for g in p.groups):raise Rejected('native_backlash_packet_header')
        result={n:getattr(p,n)for n,_ in BacklashStatus._fields_ if n not in ('abi','reserved','groups')}
        result['groups']={key:{n:getattr(g,n)for n,_ in BacklashGroup._fields_}for key,g in zip(('poison_rot','bleed_frost','sleep_madness'),p.groups)}
        return result

    def combo_status(self):
        raw=self.call(47)
        if len(raw)==4:return {'enabled':False,'ready':False,'stage':None,'reason':'resident_combo_source_unsupported'}
        if len(raw)!=ctypes.sizeof(ComboStatus):raise Rejected('native_combo_packet_size')
        p=ComboStatus.from_buffer_copy(raw)
        if p.abi!=1 or p.enabled>1 or p.ready>1 or p.eligible>1 or p.listener_mask>7 or p.marker_mask>7 or p.reserved or(p.ready and p.stage>3):raise Rejected('native_combo_packet_header')
        result={n:getattr(p,n)for n,_ in ComboStatus._fields_ if n not in ('abi','reserved','marker_remaining')}
        result['marker_remaining']=list(p.marker_remaining);result['stage']=p.stage if p.ready else None
        return result

    def marker_acknowledge(self,*,process_started,actor_epoch,expected_ack,consumed):
        raw=self.call(33,struct.pack('<4Q',process_started,actor_epoch,expected_ack,consumed))
        if len(raw)!=4:raise Rejected('native_marker_ack_abi_mismatch')
        return struct.unpack('<I',raw)[0]

    @staticmethod
    def _feedback_receipt(raw):
        if raw==struct.pack('<I',3):raise Unavailable('resident_growth_feedback_unsupported')
        if len(raw)!=48:raise Rejected('native_feedback_receipt_size')
        abi,status,reason,reserved,call,ticket,queued,finished=struct.unpack('<4I4Q',raw)
        if abi!=1 or reserved or status not in range(8):raise Rejected('native_feedback_receipt_invalid')
        return {'abi':abi,'status':status,'reason':reason,'call_id':call,'ticket':ticket,'queued_ms':queued,'finished_ms':finished,
            'meaning':'invocation receipt only; visual rendering unverified'}

    def growth_feedback(self,request):
        names=('process_started','actor_key','actor_epoch','steam_id','sequence','call_id','ticket','source_revision')
        if any(type(request.get(k)) is not int or not 0<request[k]<2**64 for k in names):raise Rejected('native_feedback_request_invalid')
        return self._feedback_receipt(self.call(35,struct.pack('<2I8Q',1,0,*(request[k] for k in names))))

    def growth_feedback_poll(self,call_id):return self._feedback_receipt(self.call(36,struct.pack('<Q',call_id)))

    def general_effect_status(self):
        raw=self.call(37)
        if raw==struct.pack('<I',3):return {'enabled':False,'bound':False}
        if len(raw)!=24:raise Rejected('native_general_status_abi_mismatch')
        abi,enabled,bound,fields,templates,reserved=struct.unpack('<6I',raw)
        # ABI 1 uses the same 37 fields across content updates. The native
        # profile stores up to NR_GENERAL_TEMPLATES entries.
        if abi!=1 or enabled not in (0,1) or bound not in (0,1) or reserved or (enabled and (fields!=37 or not 1<=templates<=192)):
            raise Rejected('native_general_status_invalid')
        return {'enabled':bool(enabled),'bound':bool(bound),'field_count':fields,'template_count':templates}

    def native_ordinary_status(self):
        raw=self.call(38)
        if raw==struct.pack('<I',3):return {'enabled':False,'bound':False}
        if len(raw)!=24:raise Rejected('native_ordinary_status_abi_mismatch')
        abi,enabled,bound,attachments,effects,reserved=struct.unpack('<6I',raw)
        if abi!=1 or enabled not in (0,1) or bound not in (0,1) or reserved or (enabled and (not 0<attachments<=128 or not effects<=512)):
            raise Rejected('native_ordinary_status_invalid')
        return {'enabled':bool(enabled),'bound':bool(bound),'attachment_count':attachments,'effect_count':effects}

    def native_ordinary_loaded_row(self,attachment):
        if type(attachment) is not int or not 0<attachment<2**31:raise Rejected('native_ordinary_attachment_id_invalid')
        raw=self.call(38,struct.pack('<i',attachment))
        if len(raw)==4:raise Unavailable('native_ordinary_loaded_row_unsupported')
        if len(raw)!=72:raise Rejected('native_ordinary_loaded_row_size')
        status=struct.unpack_from('<I',raw)[0]
        if status!=1:raise Unavailable('native_ordinary_loaded_row_unavailable:'+str(status))
        return raw[4:]

    def creation_receipts(self,after=0):
        raw=self.call(17,struct.pack('<Q',after))
        if raw==struct.pack('<I',3):raise Unavailable('resident_creation_receipts_unsupported')
        if len(raw)!=ctypes.sizeof(CreationPacket):raise Rejected('native_creation_receipts_abi_mismatch')
        data=CreationPacket.from_buffer_copy(raw)
        if data.abi!=1 or data.record_size!=ctypes.sizeof(CreationReceipt) or data.count>8 or data.source_active>1 or data.reserved:
            raise Rejected('native_creation_receipts_abi_mismatch')
        result={name:getattr(data,name) for name,_ in CreationPacket._fields_ if name not in ('abi','record_size','reserved','count','records')}
        result['records']=[];previous=after
        for r in data.records[:data.count]:
            if r.sequence<=previous or r.state>2 or r.kind not in (1,2) or r.mapped>1 or r.reserved or r.padding:
                raise Rejected('native_creation_receipt_invalid')
            value={name:getattr(r,name) for name,_ in CreationReceipt._fields_ if name not in ('reserved','padding','attachments','domain_uuid')}
            value['attachments']=list(r.attachments);value['domain_uuid']=r.domain_uuid.decode('ascii')
            result['records'].append(value);previous=r.sequence
        return result

    def creation_agree(self,*,epoch,process_started,creation_id,native_version,domain_item,domain_key,domain_revision,expected_revision):
        import uuid
        if not isinstance(domain_item,str) or not domain_item.startswith('item:'):raise Rejected('domain_item_uuid_required')
        value=str(uuid.UUID(domain_item[5:]))
        claim=CreationClaim(epoch,process_started,creation_id,native_version,domain_key,domain_revision,expected_revision,value.encode('ascii'))
        return struct.unpack('<I',self.call(18,bytes(claim)))[0]

    def creation_sources(self,after=0):
        raw=self.call(19,struct.pack('<Q',after))
        if raw==struct.pack('<I',3):raise Unavailable('resident_provider_sources_unsupported')
        if len(raw)!=ctypes.sizeof(CreationSourcesPacket):raise Rejected('native_provider_sources_abi_mismatch')
        data=CreationSourcesPacket.from_buffer_copy(raw);s=data.source
        if s.abi!=1 or s.reserved or data.reserved or data.count>8 or any(getattr(s,k)>1 for k in ('profile_valid','phase_current','account_status','session_status')):
            raise Rejected('native_provider_sources_frame_invalid')
        out={name:getattr(s,name) for name,_ in ProviderSources._fields_ if name not in ('abi','reserved')}
        out.update(epoch=data.epoch,first_sequence=data.first_sequence,last_sequence=data.last_sequence,read_ms=data.read_ms,records=[])
        previous=after
        for record in data.records[:data.count]:
            if record.sequence<=previous:raise Rejected('native_provider_sources_sequence_invalid')
            row={k:getattr(record,k) for k in ('sequence','creation_id','native_version','checked_ms')}
            for key in ('before','after'):
                q=getattr(record,key)
                if q.status>1 or q.status and q.rarity>3:raise Rejected('native_provider_quality_invalid')
                row[key]={k:getattr(q,k) for k,_ in WeaponQuality._fields_}
            out['records'].append(row);previous=record.sequence
        return out

    def redirector_origin(self):
        raw=self.call(53)
        return decode_redirector_origin(raw)

    def launch_origin(self):
        raw=self.call(20)
        if raw==struct.pack('<I',3):raise Unavailable('resident_launch_origin_unsupported')
        if len(raw)!=ctypes.sizeof(LaunchOrigin):raise Rejected('native_launch_origin_abi_mismatch')
        value=LaunchOrigin.from_buffer_copy(raw)
        if value.abi!=1 or value.status>1 or value.config_size>=16384 or value.status and (value.reason or not value.config_size or not value.caller_rva):
            raise Rejected('native_launch_origin_frame_invalid')
        out={key:getattr(value,key) for key in ('status','reason','process_started','observed_ms','caller_rva')}
        for key in ('self_module','host_module','config_path','appdata'):
            data=bytes(getattr(value,key));out[key]=data.decode('utf-16-le').split('\0',1)[0]
        out['config_text']=bytes(value.config[:value.config_size]).decode('utf-8-sig')
        import tomllib
        if out['status'] and tomllib.loads(out['config_text']).get('start_online') is True:
            out['redirector']=self.redirector_origin()
        return out

    def creation_stream(self):
        raw=self.call(23)
        if raw==struct.pack('<I',3):raise Unavailable('resident_creation_stream_unsupported')
        if len(raw)!=ctypes.sizeof(CreationStream):raise Rejected('native_creation_stream_abi_mismatch')
        value=CreationStream.from_buffer_copy(raw)
        if value.abi!=1 or value.reserved or value.active_items>value.item_capacity or value.acknowledged>value.last_sequence or value.retired_through>value.last_sequence:
            raise Rejected('native_creation_stream_invalid')
        return {key:getattr(value,key) for key,_ in CreationStream._fields_ if key not in ('abi','reserved')}

    def creation_ack(self,*,process_started,epoch,expected_ack,consumed):
        return struct.unpack('<I',self.call(23,struct.pack('<4Q',process_started,epoch,expected_ack,consumed)))[0]

    def current_items(self,after_index=0):
        raw=self.call(24,struct.pack('<I',after_index))
        if raw==struct.pack('<I',3):raise Unavailable('resident_current_items_unsupported')
        if len(raw)!=ctypes.sizeof(CurrentItems):raise Rejected('native_current_items_abi_mismatch')
        data=CurrentItems.from_buffer_copy(raw)
        if data.abi!=2 or data.count>8 or data.done>1 or not after_index<=data.next_index<=4096 or not data.done and data.next_index<=after_index:
            raise Rejected('native_current_items_page_invalid')
        out={k:getattr(data,k) for k in ('process_started','epoch','read_ms','next_index','done')};out['items']=[]
        for entry in data.items[:data.count]:
            r=entry.receipt;q=entry.quality;m=entry.metadata
            if r.kind or r.state>1 or r.reason>4 or r.mapped>1 or r.reserved or r.padding or not r.creation_id or not r.native_version:
                raise Rejected('native_current_item_invalid')
            if q.status>1 or q.status and (q.rarity>3 or q.definition!=r.definition) or m.status>1 or m.custom_status>1 or m.custom_status and not m.status:
                raise Rejected('native_current_item_metadata_invalid')
            receipt={k:getattr(r,k) for k,_ in CreationReceipt._fields_ if k not in ('reserved','padding','attachments','domain_uuid')}
            receipt.update(attachments=list(r.attachments),domain_uuid=r.domain_uuid.decode('ascii'))
            out['items'].append({'receipt':receipt,'override_skill':entry.override_skill,'spells':list(entry.spells),'quality':{k:getattr(q,k) for k,_ in WeaponQuality._fields_},
                'metadata':{k:getattr(m,k) for k in ('status','custom_status','custom_id','base_definition')}|
                           {'weapon_hex':bytes(m.weapon).hex(),'custom_hex':bytes(m.custom).hex()}})
        return out

    def actor_source(self):
        raw=self.call(22)
        if raw==struct.pack('<I',3):raise Unavailable('resident_actor_source_unsupported')
        if len(raw)!=ctypes.sizeof(ActorSource):raise Rejected('native_actor_source_abi_mismatch')
        value=ActorSource.from_buffer_copy(raw)
        if value.abi!=1 or value.profile_valid>1 or value.status>1 or value.status and (value.reason or not value.epoch):raise Rejected('native_actor_source_invalid')
        out={key:getattr(value,key) for key,_ in ActorSource._fields_ if key not in ('abi','controller_raw')}
        out.update(controller_raw_hex=bytes(value.controller_raw).hex(),binding_admitted=False)
        return out

    def equipment_source(self):
        raw=self.call(25)
        if raw==struct.pack('<I',3):raise Unavailable('resident_equipment_source_unsupported')
        if len(raw)!=ctypes.sizeof(EquipmentSource):raise Rejected('native_equipment_source_abi_mismatch')
        value=EquipmentSource.from_buffer_copy(raw)
        if value.abi!=1 or value.status>1 or value.hp_status>1 or any(value.padding) or any(x>1 for x in value.flags):raise Rejected('native_equipment_source_invalid')
        if value.status and (value.reason or not value.actor or not value.actor_epoch or value.selected_slots[0]>2 or not 3<=value.selected_slots[1]<=5):
            raise Rejected('native_equipment_selection_invalid')
        if value.hp_status and (not value.status or value.hp<0 or not 0<value.max_hp or value.hp>value.max_hp):raise Rejected('native_equipment_hp_invalid')
        return {key:list(getattr(value,key)) if key in ('handles','selected','selected_slots','flags') else getattr(value,key)
                for key,_ in EquipmentSource._fields_ if key not in ('abi','padding')}

    def effect_trace(self,after=0):
        raw=self.call(26,struct.pack('<Q',after))
        if raw==struct.pack('<I',3):raise Unavailable('resident_effect_trace_unsupported')
        return self._decode_effect(raw,after,abi=1,capacity=8)

    def effect_trace_bulk(self,after=0):
        raw=self.call(28,struct.pack('<Q',after))
        if raw==struct.pack('<I',3):raise Unavailable('resident_effect_bulk_trace_unsupported')
        return self._decode_effect(raw,after,abi=2,capacity=256)

    @staticmethod
    def _decode_effect(raw,after,*,abi,capacity):
        import math
        if len(raw)<ctypes.sizeof(EffectHeader):raise Rejected('native_effect_trace_abi_mismatch')
        packet=EffectHeader.from_buffer_copy(raw)
        expected=ctypes.sizeof(EffectPacket) if abi==1 else ctypes.sizeof(EffectHeader)+packet.count*ctypes.sizeof(EffectTrace)
        if len(raw)!=expected:raise Rejected('native_effect_trace_abi_mismatch')
        if packet.abi!=abi or packet.record_size!=ctypes.sizeof(EffectTrace) or packet.count>capacity or packet.active>1 or packet.lost>1 or packet.reserved:
            raise Rejected('native_effect_trace_frame_invalid')
        if packet.first_sequence<1 or packet.last_sequence<packet.first_sequence-1 or packet.active and (not packet.epoch or not packet.process_started):
            raise Rejected('native_effect_trace_scope_invalid')
        result={k:getattr(packet,k) for k,_ in EffectHeader._fields_ if k not in ('abi','record_size','count','reserved')};result['records']=[];previous=after;result['page_capacity']=capacity
        for index in range(packet.count):
            r=EffectTrace.from_buffer_copy(raw,ctypes.sizeof(EffectHeader)+index*ctypes.sizeof(EffectTrace))
            if r.sequence<=previous or not packet.first_sequence<=r.sequence<=packet.last_sequence or r.kind not in (18,19,20,21,22) or r.state not in (1,2,3,4) or r.observed_phase>1 or r.reserved:
                raise Rejected('native_effect_trace_record_invalid')
            value={k:getattr(r,k) for k,_ in EffectTrace._fields_ if k not in ('reserved','before','after')}
            for side in ('before','after'):
                p=getattr(r,side)
                if p.reserved or p.local_actor>1 or p.hp_status>1 or p.status&~31:raise Rejected('native_effect_trace_point_invalid')
                value[side]={k:getattr(p,k) for k,_ in EffectPoint._fields_ if k!='reserved'}
            scalar=struct.unpack('<f',struct.pack('<I',r.return_f32_bits))[0]
            value['return_f32']=scalar if r.kind in (20,21) and r.state==1 and math.isfinite(scalar) else None
            result['records'].append(value);previous=r.sequence
        return result

    def scheduler_diagnostic(self):
        raw=self.call(29)
        if raw==struct.pack('<I',3):raise Unavailable('resident_scheduler_diagnostic_unsupported')
        if len(raw)!=ctypes.sizeof(SchedulerDiagnostic):raise Rejected('native_scheduler_diagnostic_abi_mismatch')
        value=SchedulerDiagnostic.from_buffer_copy(raw)
        if value.abi!=1 or value.reason>12 or any(getattr(value,k)>1 for k in ('accepted','name_matches','manager_present','runtime_present')):
            raise Rejected('native_scheduler_diagnostic_invalid')
        return {k:getattr(value,k) for k,_ in SchedulerDiagnostic._fields_ if k!='abi'}

    def item_object_status(self):
        raw=self.call(27)
        if raw==struct.pack('<I',3):raise Unavailable('resident_item_object_status_unsupported')
        if len(raw)!=ctypes.sizeof(ItemObjectStatus):raise Rejected('native_item_object_status_abi_mismatch')
        value=ItemObjectStatus.from_buffer_copy(raw)
        if value.abi!=1 or value.destroyed>value.constructed or value.active>value.constructed:raise Rejected('native_item_object_status_invalid')
        return {k:getattr(value,k) for k,_ in ItemObjectStatus._fields_ if k!='abi'}

    def lifecycle_events(self,after=0):
        raw=self.call(21,struct.pack('<Q',after))
        if raw==struct.pack('<I',3):raise Unavailable('resident_lifecycle_source_unsupported')
        if len(raw)!=ctypes.sizeof(LifecyclePacket):raise Rejected('native_lifecycle_abi_mismatch')
        data=LifecyclePacket.from_buffer_copy(raw)
        if data.abi!=1 or data.count>8 or any(getattr(data,k)>1 for k in ('source_enabled','tracking','source_lost','current_readable')):
            raise Rejected('native_lifecycle_packet_invalid')
        if data.first_sequence<1 or data.last_sequence<data.first_sequence-1 or data.source_enabled and (not data.epoch or not data.process_started):raise Rejected('native_lifecycle_range_invalid')
        out={k:getattr(data,k) for k,_ in LifecyclePacket._fields_ if k not in ('abi','count','events')};out['events']=[];previous=after
        for event in data.events[:data.count]:
            if event.sequence<=previous or not data.first_sequence<=event.sequence<=data.last_sequence or event.kind>3 or event.source_kind not in (16,17) or event.state not in (1,2,3,4):raise Rejected('native_lifecycle_event_invalid')
            out['events'].append({k:getattr(event,k) for k,_ in LifecycleEvent._fields_});previous=event.sequence
        return out

    def inventory_evidence(self):
        raw=self.call(15)
        if raw==struct.pack('<I',3):raise Unavailable('resident_inventory_provider_unsupported')
        if len(raw)!=ctypes.sizeof(InventoryProviderStatus):raise Rejected('native_inventory_provider_abi_mismatch')
        data=InventoryProviderStatus.from_buffer_copy(raw)
        if data.abi!=1 or data.count>4 or data.creation_confirmed or data.ownership_confirmed:
            raise Rejected('native_inventory_provider_abi_mismatch')
        result={name:getattr(data,name) for name in ('last_sequence','missing_results','phase_calls')}
        result.update(creation_confirmed=False,ownership_confirmed=False,verified_semantics=False)
        result['records']=[{name:getattr(record,name) for name,_ in InventoryEvidence._fields_ if name!='reserved'} for record in data.records[:data.count]]
        return result

    def lineage_results(self,after=0):
        raw=self.call(16,struct.pack('<Q',after));size=ctypes.sizeof(LineageRecord)
        if raw==struct.pack('<I',3):raise Unavailable('resident_lineage_capture_unsupported')
        if len(raw)<40:raise Rejected('native_lineage_record_abi_mismatch')
        abi,record_size,count,installed,tracking,mode,first,last=struct.unpack_from('<6I2Q',raw)
        raw=raw[40:]
        if abi!=1 or record_size!=size or count>32 or len(raw)!=count*size or installed>1 or tracking>1 or mode>1:
            raise Rejected('native_lineage_record_abi_mismatch')
        self.lineage_capture_status={'installed':installed,'tracking':tracking,'lineage_mode':mode,'first_sequence':first,'last_sequence':last}
        def item(value):
            if not value.readable:return None
            data=bytes(value.raw)
            return {'address':value.address,'readable_mask':value.readable,'raw_hex':data.hex(),
                    'handle':struct.unpack_from('<I',data,8)[0],'definition':struct.unpack_from('<I',data,12)[0],
                    'attachment_candidates':list(struct.unpack_from('<3i',data,32))}
        def context(value,owner):
            result={name:getattr(value,name) for name in ('game_data','player_data','local_inventory','world','actor','item_manager','readable')}
            result['local_inventory_matches_this']=bool(value.readable&2 and value.local_inventory==owner)
            result['player_raw_hex']=bytes(value.player_raw).hex() if value.readable&32 else None
            result['actor_raw_hex']=bytes(value.actor_raw).hex() if value.readable&64 else None
            return result
        result=[];previous=after
        for offset in range(0,len(raw),size):
            value=LineageRecord.from_buffer_copy(raw[offset:offset+size])
            if value.sequence<=previous or value.entry.kind not in (*range(11,18),29,30) or value.state not in (1,2,3,4):raise Rejected('native_lineage_record_invalid')
            previous=value.sequence
            record={name:getattr(value,name) for name in ('sequence','call_id','parent_id','return_ms','entry_rsp','state','depth','reason')}
            record['return_value']=value.return_value if value.state in (1,2) else None
            record['entry']=raw_invocation(value.entry);record['readable_mask']=value.readable;record['verified_semantics']=False
            for phase,shift in (('before',0),('after',4)):
                record[phase]={'context':context(getattr(value,'context_'+phase),value.entry.args[0]),
                               'item':item(getattr(value,'item_'+phase)),'source_item':item(getattr(value,'source_item_'+phase)),
                               'input_raw':getattr(value,'input_'+phase) if value.readable&(2<<shift) else None,
                               'source_raw':getattr(value,'source_'+phase) if value.readable&(4<<shift) else None,
                               'status_raw':getattr(value,'status_'+phase) if value.readable&(8<<shift) else None,
                               'inventory_raw_hex':bytes(getattr(value,'inventory_'+phase)).hex() if value.readable&(1<<shift) else None}
            if value.entry.kind==29:
                from .rescue_observations import point
                for phase in ('before','after'):
                    raw_point=bytes(getattr(value,'inventory_'+phase))
                    record[phase]['rescue']=point(raw_point) if any(raw_point) and (value.state==1 or phase=='before' and value.state!=2) else None
            record['returned_entry_candidate']={'address':value.returned_entry_address,'raw_hex':bytes(value.returned_entry).hex()} if value.returned_entry_readable else None
            result.append(record)
        return result

    def results(self,after=0):
        raw=self.call(10,struct.pack('<Q',after));size=ctypes.sizeof(CallResult)
        if raw==struct.pack('<I',3):raise Rejected('native_paired_capture_unsupported')
        if len(raw)%size or len(raw)>128*size:raise Rejected('native_result_abi_mismatch')
        result=[];previous=after
        for offset in range(0,len(raw),size):
            value=CallResult.from_buffer_copy(raw[offset:offset+size])
            if value.sequence<=previous:raise Rejected('native_result_sequence_mismatch')
            previous=value.sequence
            record={name:getattr(value,name) for name in ('sequence','call_id','parent_id','return_ms','return_value','entry_rsp','state','depth','reason')}
            if value.state not in (1,2):record['return_value']=None
            record['entry']=raw_invocation(value.entry);record['readable_mask']=value.readable
            for phase,shift in (('before',0),('after',4)):
                record[phase]={
                    'owner_raw_hex':bytes(getattr(value,'owner_'+phase)).hex() if value.readable&(1<<shift) else None,
                    'inventory_raw_hex':bytes(getattr(value,'inventory_'+phase)).hex() if value.readable&(2<<shift) else None,
                    'status_raw':getattr(value,'status_'+phase) if value.readable&(4<<shift) else None,
                    'input_raw':getattr(value,'input_'+phase) if value.readable&(8<<shift) else None}
            if value.entry.kind==29:
                from .rescue_observations import point
                for phase in ('before','after'):
                    raw_point=bytes(getattr(value,'inventory_'+phase))
                    record[phase]['rescue']=point(raw_point) if any(raw_point) and (value.state==1 or phase=='before' and value.state!=2) else None
            record['returned_entry_candidate']={'address':value.returned_entry_address,'raw_hex':bytes(value.returned_entry).hex()} if value.returned_entry_readable else None
            record['verified_semantics']=False;result.append(record)
        return result

    def properties(self,actor):
        raw=self.call(7,struct.pack("<Q",actor))
        if len(raw)!=ctypes.sizeof(PropertySnapshot):raise Rejected("native_property_abi_mismatch")
        data=PropertySnapshot.from_buffer_copy(raw)
        return {"actor":data.actor,"epoch":data.epoch,"uptime_ms":data.uptime_ms,"stale":not data.uptime_ms or self.k.GetTickCount64()-data.uptime_ms>2500,
                "values":[{"status":field.status,"bits":field.bits,"format":field.format} for field in data.values]}

    def close(self):
        if self.handle:self.k.CloseHandle(self.handle);self.handle=None


class NativePipeBackend:
    """Executable game application path once a verified resident host is bound.

    actor_bindings must be produced by A's verified lifecycle hooks. A probe
    pointer is never accepted in its place. Unsupported event hooks remain empty.
    Host callbacks decode the contract payload and return actual JSON readback.
    """
    origin="game"
    game_events=frozenset()
    KINDS={"effect.upsert":1,"effect.remove":2,"resource.delta":3,"ailment.add":4,"attachment.replace":5,"display.update":6}

    def __init__(self,store,client,process,actor_bindings,*,verified_events=(),observer=None,resolver=None):
        self.store,self.client,self.process=store,client,process
        self.bindings=actor_bindings;self.observer=observer;self.resolver=resolver
        self.game_events=frozenset(verified_events)

    def context(self,run,player):
        if not self.process.alive():raise Stale("original_native_host_process_exited")
        binding=self.bindings.get((run,player))
        if not binding or binding.get("evidence")!="verified_hook":raise Unavailable("verified_actor_domain_binding_unavailable")
        if self.client.info()["proof_flags"]!=63:raise Unavailable("native_host_not_admitted")
        context=dict(binding,run=run,player=player,origin=self.origin)
        event=getattr(self,'active_flask_event',None)
        if event:
            packet=self.client.flask_packet(2**64-1)
            if not packet.get('ready') or packet.get('lost') or (packet['actor_key'],packet['actor_epoch'])!=(binding['actor_key'],binding['actor_epoch']):
                raise Stale('native_flask_action_scope_changed')
            context.update(flask_event=event,flask_packet=packet)
        event=getattr(self,'active_rune_proc_event',None)
        if event:
            packet=self.client.rune_proc_packet(2**64-1)
            if not packet.get('ready') or packet.get('lost') or (packet['actor_key'],packet['actor_epoch'])!=(binding['actor_key'],binding['actor_epoch']):
                raise Stale('native_rune_proc_action_scope_changed')
            context.update(rune_proc_event=event,rune_proc_packet=packet)
        properties=self.client.properties(binding["actor_key"])
        if properties["actor"]==binding["actor_key"] and properties["epoch"]==binding["actor_epoch"] and not properties["stale"]:
            context["properties"]=properties
        context['items']={item:dict(value) for item,value in context.get('items',{}).items()}
        for item,value in context['items'].items():
            row=self.store.db.execute('SELECT body FROM meta WHERE key=?',(self._ordinary_projection_key(run,player,item),)).fetchone()
            if not row:continue
            owned=json.loads(row[0])
            if (owned.get('slot') not in (1,2) or owned.get('item_key')!=value.get('item_key') or type(owned.get('item_revision')) is not int or
                owned['item_revision']>value.get('item_revision',0) or not isinstance(value.get('attach_slots'),list) or
                value['attach_slots'][owned['slot']]!=owned.get('attachment_id')):raise Stale('native_ordinary_owned_projection_changed')
            value['native_ordinary_projection']=owned
        return context

    @staticmethod
    def _ordinary_projection_key(run,player,item):return 'native-ordinary-projection:'+canonical([run,player,item])

    def _ticket(self,intent):
        key="native-ticket:"+str(self.process.started)+":"+intent["id"]
        prior=self.store.db.execute("SELECT body FROM meta WHERE key=?",(key,)).fetchone()
        refused=False
        if prior:
            try:
                status=self.client.poll(int(prior[0])).status
                refused=status==3 or (status==4 and intent['kind']=='attachment.replace')
            except OSError:raise Unavailable('native_previous_refusal_recheck_unavailable') from None
        with self.store.transaction():
            old=self.store.db.execute("SELECT body FROM meta WHERE key=?",(key,)).fetchone()
            # A terminal stale attachment ticket may be replaced after encoding against current slots.
            if old and not (refused and prior[0]==old[0]):return int(old[0])
            counter="native-ticket-counter:"+str(self.process.started)
            row=self.store.db.execute("SELECT body FROM meta WHERE key=?",(counter,)).fetchone()
            ticket=int(row[0])+1 if row else 1
            self.store.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)",(counter,str(ticket)))
            self.store.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)",(key,str(ticket)))
            return ticket

    def wire_source(self,intent):
        source=intent['source_key'];encoded=source.encode('utf-8')
        if len(encoded)<=127 and not source.startswith('~ne:'):return encoded
        scope=canonical([intent['run'],intent['player'],source]);key='native-source:'+scope
        with self.store.transaction():
            row=self.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
            if row:return row[0].encode('ascii')
            counter='native-source-counter';row=self.store.db.execute('SELECT body FROM meta WHERE key=?',(counter,)).fetchone()
            number=int(row[0])+1 if row else 1
            if number>=2**63:raise Unavailable('native_source_key_capacity')
            wire='~ne:'+str(number)
            self.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(counter,str(number)))
            self.store.db.execute('INSERT INTO meta VALUES(?,?)',(key,wire))
            self.store.db.execute('INSERT INTO meta VALUES(?,?)',('native-source-wire:'+wire,scope))
            return wire.encode('ascii')

    def logical_source(self,source,run,player):
        if not isinstance(source,str) or not source:raise Unavailable('native_observed_source_key_unavailable')
        if not source.startswith('~ne:'):return source
        row=self.store.db.execute('SELECT body FROM meta WHERE key=?',('native-source-wire:'+source,)).fetchone()
        if not row:raise Unavailable('native_source_alias_not_in_journal')
        scope=json.loads(row[0])
        if scope[:2]!=[run,player]:raise Stale('native_source_alias_owner_changed')
        return scope[2]

    def _receipt(self,intent,context,receipt):
        if receipt.status not in (1,2):return None
        value=receipt.observed
        if value.actor_key!=context["actor_key"] or value.actor_epoch!=context["actor_epoch"]:
            raise Stale("native_postflight_actor_changed")
        if not value.size:raise RuntimeError("native_postflight_payload_absent")
        observed=json.loads(bytes(value.data[:value.size]).decode("utf-8"))
        if not isinstance(observed,dict):raise RuntimeError("native_postflight_payload_invalid")
        if intent['kind']=='attachment.replace':
            item=context.get('items',{}).get(intent.get('item'),{})
            revision=intent.get('expected',{}).get('item_revision')
            expected_slots=list(struct.unpack('<IIQII3i3i',self.resolver(intent,context))[-3:])
            if observed.get('attach_slots')!=expected_slots:raise Stale('native_attachment_slot_readback_mismatch')
            native=(observed.get('attachment_identity_verified') is True and observed.get('verification_scope')=='native_attachment_cache_and_dispatch' and
                observed.get('native_attachment_cache_verified') is True and context.get('native_ordinary_verified') is True)
            identity=(observed.get('attachment_identity_verified') is True and observed.get('verification_scope')=='listener_free_identity_cache') or native
            if item.get('item_revision')!=revision or value.item_revision!=revision or observed.get('item_key')!=item.get('item_key') or not (identity or observed.get('actor_refresh_verified') is True):
                raise Stale('native_attachment_postflight_binding_changed')
            if native:
                slots=observed.get('attach_slots');ident=observed.get('native_ordinary_attachment')
                if not isinstance(slots,list) or len(slots)!=3 or type(ident) is not int or observed.get('native_ordinary_slot') not in (1,2) or (ident!=-1 and slots[observed['native_ordinary_slot']]!=ident):
                    raise Stale('native_ordinary_postflight_invalid')
                key=self._ordinary_projection_key(intent['run'],intent['player'],intent['item'])
                request=intent.get('payload',{}).get('native_ordinary')
                if request is not None:
                    content=getattr(self.resolver,'native_ordinary_resources',None)
                    if content is None:raise Stale('native_ordinary_postflight_C_resource_unavailable')
                    expected_id=content.resolve(request,intent['payload'].get('affix'),intent['payload'].get('affix_quality'))
                    # The cache receipt covers all three actual slots. A foreign native
                    # cost can also occupy the last slot; identify only our saved cost.
                    if slots.count(expected_id)!=1 or slots.index(expected_id) not in (1,2):
                        raise Stale('native_ordinary_postflight_identity_mismatch')
                    owned={'slot':slots.index(expected_id),'attachment_id':expected_id,'item_key':item['item_key'],'item_revision':revision}
                    self.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,canonical(owned)))
                else:self.store.db.execute('DELETE FROM meta WHERE key=?',(key,))
        return {"verified":True,"origin":self.origin,"run":intent["run"],"player":intent["player"],
                "actor_epoch":value.actor_epoch,"observed":observed}

    def execute(self,intent,context):
        allowed={'positive:3':'positive.03','ordinary:hp':'ordinary.hp'}
        source=intent.get('source_key')
        if context.get('general_effects_verified') is True and isinstance(source,str):
            logical=source.replace(':','.',1)
            if source.startswith('positive:') and source[9:].isdecimal():logical='positive.'+source[9:].zfill(2)
            # The C codec and native finite policy still decide whether the
            # exact logical resource, fields and filters are executable.
            if logical=='attributes' or logical.startswith(('positive.','ordinary.','special.')):allowed[source]=logical
        partial=(context.get('equipment_partial_test_basis_verified') is True and source in allowed and
            ((intent['kind']=='effect.upsert' and intent.get('payload',{}).get('logical_key')==allowed[source]) or
             (intent['kind']=='effect.remove' and intent.get('payload',{}).get('logical_key')==source)))
        if (intent['kind'] in ('resource.delta','ailment.add') and context.get('flask_event') and
            context.get('equipment_partial_test_basis_verified') is True):partial=True
        if (intent['kind']=='effect.remove' and context.get('removal_subset_verified') is True
                and source in allowed and intent['payload'].get('logical_key')==source):
            partial=True
        if intent['kind'] in ('effect.upsert','effect.remove','resource.delta','ailment.add') and context.get('production_candidate') is True and context.get('equipment_scope_verified') is not True and not partial:
            raise Unavailable('native_six_slot_equipment_scope_unavailable')
        if intent['kind'] in ('effect.upsert','effect.remove','resource.delta','ailment.add') and context.get('production_candidate') is True and context.get('equipment_projection_matches') is not True and not partial:
            raise Unavailable('native_equipment_projection_changed')
        if intent["kind"]=="effect.upsert" and type(context.get("native_source")) is not int:
            raise Unavailable("observed_native_source_argument_unavailable")
        if intent["kind"] in ("resource.delta","ailment.add"):
            from .properties import encode_action
            payload=encode_action(intent,context)
        else:
            if self.resolver is None:raise Unavailable("native_content_resolver_unavailable")
            payload=self.resolver(intent,context)
        source=self.wire_source(intent)
        if len(payload)>2048 or len(source)>127:raise Unavailable("native_operation_exceeds_bounded_payload")
        op=Operation();op.abi=1;op.kind=self.KINDS[intent["kind"]];op.ticket=self._ticket(intent)
        op.actor_key=context["actor_key"];op.actor_epoch=context["actor_epoch"]
        op.item_revision=intent.get("expected",{}).get("item_revision",0)
        deadline=intent.get("expires_at_ms",0)
        if deadline and 'run_to_uptime_ms' in context:
            first=self.client.bootstrap()['scheduler']['first_uptime_ms']
            if not first:raise Unavailable('native_scheduler_clock_unavailable')
            deadline+=context['run_to_uptime_ms']-first
            if deadline<=0:raise Stale('intent_expired')
        op.deadline_ms=deadline;op.source_revision=intent.get("expected",{}).get("source_revision",0);op.source_key=source;op.payload_size=len(payload)
        op.payload[:len(payload)]=payload
        def retire_attachment_ticket():
            key="native-ticket:"+str(self.process.started)+":"+intent["id"]
            self.store.db.execute("DELETE FROM meta WHERE key=? AND body=?",(key,str(op.ticket)))
        status=self.client.submit(op)
        if status==4 and intent["kind"]=="attachment.replace":
            retire_attachment_ticket()
            raise Unavailable("native_attachment_readback_pending")
        if status==3:raise Unavailable("native_host_operation_unavailable")
        if status in (4,5,6,7):raise RuntimeError("native_submit_rejected:"+str(status))
        deadline=time.monotonic()+1
        while time.monotonic()<deadline:
            receipt=self.client.poll(op.ticket)
            try:value=self._receipt(intent,context,receipt)
            except Stale as exc:
                if str(exc)!='native_attachment_slot_readback_mismatch':raise
                retire_attachment_ticket()
                raise Unavailable('native_attachment_readback_pending') from exc
            if value:return value
            if receipt.status in (3,7):raise Unavailable('native_phase_preflight_refused:'+str(receipt.status))
            if receipt.status==4:
                if intent['kind']=='attachment.replace':
                    retire_attachment_ticket()
                    raise Unavailable('native_attachment_readback_pending')
                raise Stale('native_phase_preflight_stale')
            if receipt.status not in (0,):raise RuntimeError("native_application_not_verified:"+str(receipt.status))
            time.sleep(.01)
        raise TimeoutError("native_phase_not_observed_application_outcome_unknown")

    def fence(self,intent):
        if intent["kind"] not in ("effect.upsert","effect.remove","attachment.replace"):return
        revision=intent.get("expected",{}).get("source_revision")
        if revision is None:return
        binding=self.bindings.get((intent["run"],intent["player"]))
        if not binding:return
        status=self.client.fence(binding["actor_key"],binding["actor_epoch"],self.wire_source(intent).decode('utf-8'),revision)
        if status not in (0,3,4):raise Unavailable("native_source_fence_failed:"+str(status))

    def cancel(self,intent):
        key="native-ticket:"+str(self.process.started)+":"+intent["id"]
        row=self.store.db.execute("SELECT body FROM meta WHERE key=?",(key,)).fetchone()
        if row:return self.client.cancel_ticket(int(row[0]))
        return None

    def reconcile(self,intent):
        try:
            context=self.context(intent["run"],intent["player"])
            key="native-ticket:"+str(self.process.started)+":"+intent["id"]
            row=self.store.db.execute("SELECT body FROM meta WHERE key=?",(key,)).fetchone()
            if not row:return None
            if intent["kind"] in ("effect.upsert","attachment.replace"):
                if self.observer is None:return None
                current=self.observer(intent["run"],intent["player"])
                proof=current.get("verified_intents",{}).get(intent["id"])
                if not proof or proof.get("actor_epoch")!=context["actor_epoch"] or proof.get("present") is not True:return None
            return self._receipt(intent,context,self.client.poll(int(row[0])))
        except (Stale,Unavailable,OSError):return None

    def observe(self,run,player):
        if self.observer:return self.observer(run,player)
        from .properties import observation
        binding=self.bindings.get((run,player))
        properties=self.client.properties(binding["actor_key"]) if binding else {}
        if properties.get("stale") or binding and (properties.get("actor"),properties.get("epoch"))!=(binding["actor_key"],binding["actor_epoch"]):properties={}
        return observation(properties)

    def capabilities(self,contract):
        ready=self.client.info()["proof_flags"]==63 and self.process.alive()
        return {"callable":ready,"native_effects":ready,"actor_isolated_effects":ready,"actual_attributes":bool(self.observer),
                "events":{name:{"available":ready and name in self.game_events,"reason":None if name in self.game_events else "verified_game_hook_unavailable"} for name in contract.spec["event"]["types"]}}

    def close(self):
        self.client.close();self.process.close()
        return {"origin":"game","cleanup":"resident_host_must_remove_owned_effects_on_admitted_engine_phase"}
