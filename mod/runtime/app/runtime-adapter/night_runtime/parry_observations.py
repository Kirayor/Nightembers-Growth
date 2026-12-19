"""Read paired native parry facts without granting gameplay growth."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import struct
import time

from .protocol import Rejected, canonical
from .item_skill import resolve as resolve_item_skill


def point(raw):
    if len(raw) != 80:
        raise Rejected('parry_observation_point_size')
    values = struct.unpack('<II7QIIIi', raw)
    if values[0] != 1 or values[1] & ~63:
        raise Rejected('parry_observation_point_abi')
    result = dict(zip(('module', 'target', 'source', 'packet', 'reaction', 'local', 'target_handle'), values[2:9]))
    result.update(abi=values[0], readable=values[1],
                  packet_kind=values[9] if values[1] & 2 else None,
                  reaction_flags=values[10] if values[1] & 4 else None,
                  reaction_kind=values[11] if values[1] & 4 else None,
                  target_hp=values[12] if values[1] & 32 else None)
    return result


def describe(record):
    if record['entry']['kind'] != 30:
        raise Rejected('parry_observation_kind')
    snapshots = []
    for phase in ('before', 'after'):
        raw = record[phase].get('inventory_raw_hex')
        snapshots.append(point(bytes.fromhex(raw)) if raw else None)
    before, after = snapshots
    paired = bool(record['state'] == 1 and before and after and
                  all(p['readable'] & 27 == 27 for p in snapshots) and
                  all(before[k] == after[k] for k in ('module', 'target', 'source', 'packet', 'local', 'target_handle', 'packet_kind')))
    accepted = bool(record['return_value'] & 255) if paired else None
    local_source = bool(paired and before['source'] == before['local'] and before['local'] and
                        before['target'] != before['source'])
    # Neither reaction kind nor full boss stagger gates this observation.
    # Qualification of the specific weapon-counter path is handled below.
    evidence = [source_evidence(record[phase].get('context', {})) for phase in ('before', 'after')]
    caller = record['entry'].get('caller_rva')
    return dict(sequence=record['sequence'], call_id=record['call_id'],
                before=before, after=after, paired=paired,
                native_accepted=accepted, local_source=local_source,
                parry_packet=before['packet_kind'] == 0x40 if before else None,
                source_before=evidence[0], source_after=evidence[1],
                selected_weapons_before=selected_weapons(record['before'],evidence[0]),
                selected_weapons_after=selected_weapons(record['after'],evidence[1]),
                call_path={0x43f21b: 'generated_counter_packet', 0x43f4d4: 'direct_parry_packet'}.get(caller, 'unknown'),
                canonical_event=None, shield_source_verified=False)


def source_evidence(context):
    raw = context.get('player_raw_hex')
    if raw is None:  # v52 recordings did not include source equipment.
        return None
    raw = bytes.fromhex(raw)
    if len(raw) != 128:
        raise Rejected('parry_source_point_size')
    values = struct.unpack('<II5Q9I8sI', raw[:96])
    abi, readable = values[:2]
    if abi not in (1,2,3,4) or readable & ~3:
        raise Rejected('parry_source_point_abi')
    source, handle, controller, selection, table = values[2:7]
    count, right, left = values[7:10]
    handles = list(values[10:16])
    if readable & 2 and not (6 <= count <= 32 and right <= 2 and left <= 2):
        raise Rejected('parry_source_selection_invalid')
    packet = context.get('actor_raw_hex')
    packet = bytes.fromhex(packet) if packet is not None else None
    if packet is not None and len(packet) != 256:
        raise Rejected('parry_packet_snapshot_size')
    inventory=None
    if abi>=4 and packet is not None:
        epoch,layout,valid=struct.unpack_from('<QII',packet)
        if layout not in (0,1) or valid not in (0,1) or valid and layout!=1:
            raise Rejected('parry_inventory_layout')
        if valid:
            items=[]
            for offset in range(16,256,40):
                ident,version,item_handle,definition,custom,*attachments=struct.unpack_from('<QQII4i',packet,offset)
                items.append(dict(creation_id=ident,native_version=version,handle=item_handle,definition=definition,
                                  custom_id=custom,attachments=attachments,domain_key=0,domain_uuid=''))
            inventory=dict(creation_epoch=epoch,items=items)
        packet=None
    semantic=None
    if abi>=3:
        epoch,window,weapon,guard,base,weapon_type,valid,processed=struct.unpack('<QQHHiHHI',raw[96:])
        if valid&~3:raise Rejected('parry_source_semantics_invalid')
        semantic=dict(actor_epoch=epoch,window_flags=window,weapon_reference=weapon,guard_reference=guard,
                      base_skill=base,weapon_type=weapon_type,valid=valid,already_processed=processed)
    return dict(abi=abi, source=source, source_handle=handle if readable & 1 else None,
                semantics=semantic,inventory=inventory,
                equipment_readable=bool(readable & 2),
                selected_slots=[right, left + 3] if readable & 2 else None,
                selected_handles=[handles[right], handles[left + 3]] if readable & 2 else None,
                handles=handles if readable & 2 else None,
                flags=list(values[16][:6]) if readable & 2 else None,
                controller=controller, selection=selection, table=table,
                packet_prefix_hex=packet[:0xc0].hex() if packet else None,
                packet_tail_2b0_hex=packet[0xc0:0xd8].hex() if packet else None,
                packet_word_40=struct.unpack_from('<I', packet, 0x40)[0] if packet else None)


def selected_weapons(snapshot,source):
    """Immutable event-time item facts, not an assertion about the active skill."""
    if not source or source['abi']<2 or not source['equipment_readable']:
        return None
    result={}
    names=('left','right') if source['abi']>=3 else ('right','left')
    for index,(hand,field) in enumerate(zip(names,('item','source_item'))):
        item=snapshot.get(field)
        if not item or item['readable_mask']!=7 or item['handle']!=source['selected_handles'][index]:
            result[hand]=None
        else:
            result[hand]={k:item[k] for k in ('handle','definition','raw_hex')}
            semantic=source.get('semantics')
            base=semantic['base_skill'] if semantic and semantic['valid']==3 and semantic['guard_reference']==index and semantic['base_skill']>=0 else None
            result[hand]['skill']=resolve_item_skill(item,base)
    return result


def qualified(record, skills):
    """Accepted weapon-window counter, with the parent's native duplicate guard.

    Both observed native paths can resolve a local weapon parry.
    The successful native call ID is the delivery key; packet addresses and
    full-stagger reaction codes are deliberately not used as keys or gates.
    """
    d=describe(record)
    if not (d['paired'] and d['native_accepted'] and d['local_source'] and
            d['parry_packet'] and d['call_path'] in ('generated_counter_packet','direct_parry_packet')):return None
    a,b=d['source_before'],d['source_after']
    if not a or not b or not a['equipment_readable'] or not b['equipment_readable']:return None
    before,after=a.get('semantics'),b.get('semantics')
    if not before or not after or before['valid']!=3 or after['valid']!=3:return None
    if before['guard_reference'] not in (0,1) or before['weapon_reference']!=before['guard_reference'] or not before['actor_epoch']:return None
    if not before['window_flags']&(1<<38) or before['already_processed']&16:return None
    if any(before[k]!=after[k] for k in ('weapon_reference','guard_reference','actor_epoch','base_skill','weapon_type')):return None
    if a['handles']!=b['handles'] or a['selected_slots']!=b['selected_slots']:return None
    hand=('left','right')[before['guard_reference']]
    one,two=d['selected_weapons_before'][hand],d['selected_weapons_after'][hand]
    if not one or not two or any(one[k]!=two[k] for k in ('handle','definition','skill')):return None
    if one['skill']['param_id'] not in skills:return None
    return dict(actor=d['before']['source'],actor_epoch=before['actor_epoch'],
                handle=one['handle'],definition=one['definition'],skill_id=one['skill']['param_id'],
                weapon_type=before['weapon_type'],handles=a['handles'],selected_slots=a['selected_slots'],
                inventory=a['inventory'] if a['inventory'] is not None and a['inventory']==b['inventory'] else None)


def record(client, output, seconds):
    if type(seconds) is not int or not 1 <= seconds <= 900:
        raise ValueError('seconds must be 1..900')
    after = 0
    deadline = time.monotonic() + seconds
    with Path(output).open('x', encoding='utf-8') as stream:
        def save(value):
            stream.write(canonical(value) + '\n')
            stream.flush()
        save(dict(kind='source', bootstrap=client.bootstrap(), canonical_events=False))
        while time.monotonic() < deadline:
            rows = client.lineage_results(after)
            status = client.lineage_capture_status
            if status['first_sequence'] > after + 1:
                save(dict(kind='source_loss', expected=after + 1, first=status['first_sequence']))
            for row in rows:
                save(dict(kind='native_observation', description=describe(row), raw=row))
                after = row['sequence']
            if not status['tracking'] and after >= status['last_sequence']:
                break
            if len(rows) < 32:
                time.sleep(.05)
        save(dict(kind='finished', last_sequence=after, status=client.capture_status(), canonical_events=False))
    return after


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pipe', required=True)
    parser.add_argument('--expected-server-pid', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seconds', type=int, default=180)
    args = parser.parse_args()
    if args.expected_server_pid <= 0 or not 1 <= args.seconds <= 900:
        parser.error('positive server pid and seconds 1..900 required')
    from .native_pipe import PipeClient
    with closing(PipeClient(args.pipe, expected_server_pid=args.expected_server_pid)) as client:
        last = record(client, args.output, args.seconds)
    print(json.dumps(dict(output=str(args.output.resolve()), last_sequence=last, canonical_events=0)))


if __name__ == '__main__':
    main()
