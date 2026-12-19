"""Persist actual current inventory; never infer saved-item identity after restart."""
import json
import struct
from .backend import Unavailable,Stale
from .protocol import canonical


class InventoryCheckpoint:
    def __init__(self,runtime):self.r=runtime;self.latest={'available':False,'reason':'native_inventory_not_observed'}

    def observe(self,source,actor,observed):
        r=self.r;reader=getattr(r.backend.client,'inventory_observations',None)
        if reader is None:return
        try:
            packet=reader();scope=r.native_run.scope
            if not packet['valid']:raise Unavailable('native_inventory_observation_invalid:'+str(packet['reason']))
            if ((packet['process_started'],packet['steam_id'],packet['actor'],packet['actor_epoch'])!=
                (r.info['process_started'],source['steam_id'],actor['actor'],actor['epoch'])or
                scope['account']!='account:steam:'+str(packet['steam_id'])or not 0<=r.backend.client.uptime_ms()-packet['read_ms']<2500):
                raise Stale('native_inventory_checkpoint_scope_changed')
            run=r.ingress.run;player=r.ingress.players[r.account];ids=r.ingress.ids;view=r.rules.snapshot(run,player)
            observed.inventory_frame=(packet['actor'],packet['actor_epoch'],packet['read_ms'])
            observed.inventory_items={value['receipt']['handle']:value['receipt'] for value in packet['items']}
            weapons={v['item']:v for v in view.get('weapons',[])};confirmed=[];unknown=[]
            for value in packet['items']:
                rec=value['receipt'];token='creation:native:'+str(packet['process_started'])+':'+str(packet['creation_epoch'])+':'+str(rec['creation_id'])
                item=ids.item_id(run,token)if rec['creation_id']else None
                if item:
                    state=ids.item(item)
                    if (rec['domain_uuid']!=item[5:]or rec['domain_key']!=ids.native_key(item)or rec['domain_revision']!=state.get('revision')or
                        state.get('owner')!=player or state.get('definition')!=rec['definition']):
                        unknown.append(rec['handle']);continue
                    confirmed.append(dict(item=item,native_token=token,native_identity=rec,stored_weapon=weapons.get(item)))
                else:
                    custom=rec['custom_id']
                    if custom<0:custom=struct.unpack_from('<i',bytes.fromhex(value['native_item_hex']),0x44)[0]
                    if observed._outside_reason(rec,{'process_started':packet['process_started'],'epoch':packet['creation_epoch']},{'metadata':{'custom_id':custom}})is None:
                        unknown.append(rec['handle'])
            present={v['item']for v in confirmed};unresolved=sorted(set(weapons)-present)
            key='native-inventory-checkpoint:'+run+':'+str(packet['process_started'])
            prior=[]
            for row in r.store.db.execute('SELECT key,body FROM meta WHERE key LIKE ?',('native-inventory-checkpoint:'+run+':%',)).fetchall():
                if row[0]==key:continue
                saved=json.loads(row[1])
                if(saved.get('account'),saved.get('save_namespace'))==(scope['account'],scope['save_namespace']):prior.append(saved['observation']['process_started'])
            body=dict(version=1,run=run,player=player,account=scope['account'],save_namespace=scope['save_namespace'],
                native_lifecycle=dict(epoch=scope['epoch'],last_sequence=scope['last_sequence']),observation=packet,confirmed_items=confirmed,
                unresolved_managed_handles=unknown,unresolved_stored_items=unresolved,
                automatic_cross_process_match=False,missing_game_fact='game-persisted unique weapon key and verified save/load association; raw object bytes, handle, definition and slot are not that key')
            r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,canonical(body)))
            self.latest=dict(available=True,read_ms=packet['read_ms'],process_started=packet['process_started'],actor_epoch=packet['actor_epoch'],
                checkpoint_key=key,observed_weapons=len(packet['items']),confirmed_items=sorted(present),unresolved_managed_handles=unknown,
                unresolved_stored_items=unresolved,prior_processes=sorted(prior),automatic_cross_process_match=False,
                status='awaiting_native_saved_item_identity'if prior and unresolved else 'current_inventory_observed',
                missing_game_fact=body['missing_game_fact'])
        except (Unavailable,Stale)as exc:self.latest={'available':False,'reason':str(exc),'automatic_cross_process_match':False}
