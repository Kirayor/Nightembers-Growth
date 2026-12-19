"""Match authenticated native drop and inventory-accepted pickup receipts."""
import copy
import uuid

from .backend import Unavailable, Stale
from .protocol import Rejected, canonical


def validate(peer, proof, source):
    if proof is None:return
    raw=proof.get('record',{})
    if (proof.get('kind') not in ('drop','pickup') or
        proof.get('process_started')!=source['process_started'] or
        raw.get('steam_id')!=int(peer.rsplit(':',1)[1]) or
        type(raw.get('uid')) is not int or raw['uid']<=0 or
        type(raw.get('sequence')) is not int or raw['sequence']<=0 or
        not isinstance(raw.get('payload_hex'),str)):
        raise Rejected('shared_transfer_scope_invalid')
    try:payload=bytes.fromhex(raw['payload_hex'])
    except ValueError:raise Rejected('shared_transfer_payload_invalid') from None
    if len(payload)!=72:raise Rejected('shared_transfer_payload_invalid')
    if proof['kind']=='drop':
        if raw.get('kind')!=1 or not raw.get('old_item',{}).get('domain_key'):
            raise Rejected('shared_transfer_drop_proof_incomplete')
    elif (raw.get('flags')!=31 or raw.get('reason')!=0 or
          raw.get('new_handle')!=raw.get('inventory_item',{}).get('handle') or
          not raw.get('inventory_item',{}).get('creation_id')):
        raise Rejected('shared_transfer_pickup_not_accepted')


def prepare(state,peer,report,source,basis):
    """Called before any reduction; unpaired receipts remain retryable."""
    drops=copy.deepcopy(state.get('drops',{}));proof=report.get('transfer')
    for event in report['events']:
        if event['type']=='weapon.acquired':
            item=source['items'].get(event.get('item'))
            for drop in drops.values():
                if drop['item']==item:drop['consumed']=True
    if not proof:return drops,None
    raw=proof['record'];event=report['events'][-1]
    if proof['kind']=='drop':
        local=event.get('item');item=source['items'].get(local)
        weapon=basis['weapons'].get(item)
        if (event['type']!='weapon.dropped' or local!='item:'+raw['old_item']['domain_uuid'] or
            not weapon or weapon['owner']!=source['player'] or
            weapon['definition']!=raw['old_item']['definition']):
            raise Rejected('shared_transfer_drop_owner_mismatch')
        key=canonical([peer,proof['process_started'],proof['source_epoch'],raw['sequence']])
        for drop in drops.values():
            if drop['item']==item:drop['consumed']=True
        drops[key]=dict(peer=peer,item=item,proof=proof,consumed=False)
        return drops,None
    if len(report['events'])!=1 or event['type']!='tick':raise Rejected('shared_transfer_claim_event_invalid')
    local=proof.get('item')
    if not isinstance(local,str) or not local.startswith('item:'):raise Rejected('shared_transfer_local_item_missing')
    matches=[]
    for key,drop in drops.items():
        old=drop['proof']['record'];weapon=basis['weapons'].get(drop['item'])
        if (not drop['consumed'] and drop['peer']!=peer and old['uid']==raw['uid'] and
            old['payload_hex']==raw['payload_hex'] and weapon and weapon['owner'] is None and
            weapon.get('dropped_by')==state['sources'][drop['peer']]['player']):matches.append((key,drop))
    if not matches:raise Rejected('shared_transfer_waiting_source_drop')
    if len(matches)!=1:raise Rejected('shared_transfer_ambiguous_drop')
    key,drop=matches[0];old=drop['proof']['record']['old_item'];new=raw['inventory_item']
    if any(new.get(k)!=old.get(k) for k in ('definition','attachments')):
        raise Rejected('shared_transfer_native_payload_mismatch')
    if local in source['items'] and source['items'][local]!=drop['item']:
        raise Rejected('shared_transfer_identity_collision')
    source['items']={k:v for k,v in source['items'].items() if v!=drop['item']}
    source['items'][local]=drop['item'];drop['consumed']=True
    transfer=dict(event,run=report['run'],item=drop['item'],player=source['player'],
        id='event:'+str(uuid.uuid5(uuid.NAMESPACE_URL,report['id']+':native-transfer')),
        type='weapon.transferred',payload=dict(from_player=state['sources'][drop['peer']]['player'],to_player=source['player']))
    return drops,transfer


def pickup_payload(loop,source,rec,entry,q,stream):
    if rec['kind']!=1:return None
    r=loop.runtime;client=r.backend.client
    if rec.get('domain_key'):
        own=loop.replica.state['weapons'].get('item:'+rec['domain_uuid'])
        if own and (own['owner']==loop.scope[1] or own.get('dropped_by')==loop.scope[1]):return None
    packet=client.pickup_observations()
    if not packet['enabled'] or packet['process_started']!=stream['process_started']:return None
    records=[];cursor=0
    while True:
        records.extend(packet['records'])
        if not packet['records'] or packet['records'][-1]['sequence']>=packet['last_sequence']:break
        cursor=packet['records'][-1]['sequence'];packet=client.pickup_observations(cursor)
    candidates=[raw for raw in records if raw['inventory_item']['creation_id']==rec['creation_id']]
    if not candidates:
        if packet.get('lost'):raise Unavailable('shared_transfer_pickup_history_gap')
        return None
    raw=candidates[-1]
    if raw['flags']!=31 or raw['reason']!=0:raise Unavailable('shared_transfer_pickup_not_accepted')
    actor=client.actor_source()
    if not actor['status'] or (actor['actor'],actor['epoch'])!=(raw['actor'],raw['actor_epoch']):
        raise Unavailable('shared_transfer_pickup_actor_changed')
    if (raw['steam_id']!=int(r.account.rsplit(':',1)[1]) or not entry or
        any(raw['inventory_item'][k]!=rec[k] for k in ('creation_id','definition','attachments')) or
        entry['receipt']['handle']!=raw['new_handle']):raise Stale('shared_transfer_current_item_changed')
    # Own re-pickups already have the local UID lineage handled by transfers.py.
    token='creation:native:'+str(stream['process_started'])+':'+str(stream['epoch'])+':'+str(rec['creation_id'])
    item=r.ingress.ids.stable('item',r.ingress.run,token,evidence='verified_hook')
    key='pickup:'+token;saved=loop._get(key)
    if saved is None:
        proof=dict(kind='pickup',process_started=packet['process_started'],source_epoch=packet['source_epoch'],record=raw,item=item)
        # This transport claim runs while native creation facts are being read,
        # before the current snapshot installs its general hook manifest.
        fact=dict(v=1,id='event:'+str(uuid.uuid5(uuid.UUID(loop.request['id']),r.account+token)),
            type='tick',run=loop.scope[0],player=loop.scope[1],origin=r.backend.origin,
            time_ms=r.native_run.clock(rec['occurred_ms']),payload={})
        saved=dict(batch=str(uuid.uuid5(uuid.UUID(loop.request['id']),fact['id'])),events=[fact],transfer=proof)
        loop._put(key,saved)
    if not loop._get(key+':complete'):
        loop.pump()
        loop._put('pending',saved)
        try:loop.pump()
        except Rejected as exc:
            if str(exc)!='shared_transfer_waiting_source_drop':raise
            from .shared_native_loop import SharedWaiting
            raise SharedWaiting(str(exc)) from None
        loop._put(key+':complete',True)
    weapon=loop.replica.state['weapons'].get(item)
    if not weapon or weapon['owner']!=loop.scope[1]:raise Unavailable('shared_transfer_recipient_result_pending')
    # The next acquisition advances the same weapon's revision, even on a
    # different machine. Starting its local incarnation at revision zero would
    # conflict with the authority's already-grown/upgraded attachment revision.
    current=r.ingress.ids.item(item);revision=weapon.get('item_revision',0)
    if current.get('owner') is None and current.get('revision',0)<revision:
        current.update(owner=None,definition=weapon['definition'],quality=weapon['quality'],revision=revision)
        r.store.db.execute('UPDATE identity SET data=? WHERE id=?',(canonical(current),item))
    if not q or not q['after']['status'] or q['after']['rarity']!=weapon['quality']:
        raise Unavailable('shared_transfer_loaded_quality_pending')
    from .observed_solo import weapon_fields
    caps=source.resolve_capabilities(weapon_fields(entry['metadata']))
    if (weapon.get('generation')or{}).get('source')=='reward-armament':
        from .observed_solo import loaded_capabilities
        caps=loaded_capabilities(source,rec,entry,stream)
    return dict(definition=weapon['definition'],quality=weapon['quality'],capabilities=caps,
        affix=weapon['affix'],affix_quality=weapon['affix_quality'])
