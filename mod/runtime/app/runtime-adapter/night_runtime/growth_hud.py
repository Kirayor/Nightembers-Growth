"""C display-only markers from B counters and native exclusion evidence."""
import json
from pathlib import Path
from .growth_hud_profile import load
from .protocol import ROOT,canonical
from .growth_view import PER_ITEM
from .known_equipment import observe as known_equipment
from .backend import Unavailable,Stale

def counts(view,groups,actual_sources,now,held_slots=None):
    if len(groups)!=35:raise ValueError('hud_group_count_changed')
    result={key:0 for key in groups}
    # Slots describe hands, not families. B owns the actual individual counter;
    # temporary/unknown progress and unconfirmed hands never borrow a count.
    if view.get('growth_scope')==PER_ITEM and isinstance(held_slots,dict):
        weapons={w['item']:w for w in view.get('weapons',[])};reported=view.get('item_growth') or {};seen=set()
        for index,hand in ((0,'right'),(1,'left')):
            item=held_slots.get(hand);weapon=weapons.get(item)
            if not weapon or item in seen:continue
            seen.add(item);progress=weapon.get('growth_progress') or {};value=progress.get('count')
            if type(value)is int and value>=0 and type(reported.get(item))is int and reported[item]==value:result[groups[index]]=value
    active={e['source_key']:e for e in view.get('active_effects',[])if e.get('game_applied') and e['source_key']in actual_sources}
    source='special:team_rescue'
    if source in active:
        expiries=(active[source].get('planned')or{}).get('stack_expiries_ms',[])
        result[groups[34]]=sum(type(v)is int and v>now for v in expiries)
    return result

def display_counts(values, groups):
    display = dict(values)
    for hand, overflow in zip(groups[:2], groups[2:4]):
        if values[hand] > 99:
            display[hand] = 0
            display[overflow] = 1
    return display

class GrowthHud:
    def __init__(self,runtime):
        self.r=runtime;self.resolver=None;self.latest=None;self.last_selection=None
        self.switch_cache=None

    def refresh_selection(self,equipment=None):
        r=self.r
        if self.last_selection is None or not r.backend.fresh():return
        prior=r.observed_source.equipment
        if not prior:return
        if equipment is None:equipment=r.backend.client.equipment_source()
        # Fast refresh only for a hand switch within the verified inventory.
        if (equipment.get('status')!=1 or prior.get('status')!=1 or
            any(equipment[k]!=prior[k] for k in ('actor','actor_epoch','handles')) or
            equipment['read_ms']<prior['read_ms'] or
            equipment['selected']!=[equipment['handles'][i] for i in equipment['selected_slots']]):return
        selection=self._selection(equipment)
        if selection[:-1]==self.last_selection[:-1] and selection[-1]!=self.last_selection[-1]:
            self.reconcile(equipment,hand_switch=True)

    def _selection(self,equipment):
        return (self.r.backend.scope,equipment['actor'],equipment['actor_epoch'],
                tuple(equipment['handles']),tuple(equipment['selected_slots']))

    def _slots(self,view,native,equipment,verified=None):
        r=self.r;snapshot=r.backend.snapshot;actor=snapshot['actor']
        if ((view.get('run'),view.get('player'),view.get('actor_epoch'),view.get('binding_epoch'))!=
            (*r.backend.scope,actor['epoch'],actor['binding_epoch'])):return None
        if (not r.backend.fresh() or not equipment or equipment.get('status')!=1 or
            equipment.get('actor_epoch')!=actor['epoch'] or not -250<=native['read_ms']-equipment['read_ms']<2500):return None
        if verified is not None and all(i in verified for i in equipment['selected_slots']):return verified
        try:facts=known_equipment(r.observed_source,snapshot,equipment)
        except (Unavailable,Stale):return None
        bindings=r.backend.bindings.get(r.backend.scope,{}).get('items',{})
        return {slot['slot']:slot.get('item') for slot in facts['slots']
                if slot['classification'] in ('empty','unmanaged') or
                (slot['classification']=='managed' and slot['item'] in bindings)}

    def reconcile(self,equipment=None,*,hand_switch=False):
        r=self.r;client=r.backend.client
        cache=self.switch_cache if hand_switch else None
        self.switch_cache=None
        if r.backend.origin!='game' or not client or not hasattr(client,'hud_status'):return
        status=client.hud_status()
        if not status.get('enabled'):return
        self.latest=dict(status,rendered_verified=False)
        if not status['ready']:return
        if not (r.backend.snapshot or {}).get('actor'):
            self.latest['reason']='actor_snapshot_pending'
            return
        actor=r.backend.snapshot['actor'];scope=(r.info['process_started'],actor['key'],actor['epoch'],int(r.account.split(':')[-1]))
        if tuple(status[k]for k in ('process_started','actor_key','actor_epoch','steam_id'))!=scope:return
        if self.resolver is None:
            directory=ROOT/'growth-hud-resources'
            if not directory.is_dir():directory=ROOT/'content-delivery/scratch/hand-hud-range-20261120/runtime-resources'
            self.resolver=load(directory)
        groups=sorted(self.resolver.data['groups'],key=lambda k:self.resolver.data['groups'][k]['base'])
        native=client.production_status()
        if not native.get('ready') or native.get('proof_flags')!=63:return
        if tuple(native[k]for k in ('process_started','actor_key','actor_epoch','steam_id'))!=scope:return
        sources={e['source_key']for e in native.get('active_effects',[])}
        ready=self.resolver.data.get('display_mode')=='held-items-per-hand'
        equipment=r.observed_source.equipment if equipment is None else equipment
        selection=self._selection(equipment) if equipment and equipment.get('status')==1 else None
        reusable=(cache is not None and selection and cache[0] is r.backend.snapshot
                  and cache[1]==selection[:-1] and cache[2]==r.rules.db.total_changes
                  and cache[3]==r.store.db.total_changes)
        view=cache[4] if reusable else r.rules.snapshot(*r.backend.scope)
        slots=self._slots(view,native,equipment,cache[5] if reusable else None) if ready else None
        hands={hand:slots[i] for hand,i in zip(('left','right'),equipment['selected_slots'])
               if i in slots} if slots is not None else {}
        values=counts(view,groups,sources,r.backend.snapshot['run_ms'],hands)
        display=display_counts(values,groups)
        ids=[self.resolver.resolve(key,display[key],same_icon_ordinary_absent=status['groups'][i]['ordinary_absent'])['effect_id']or 0 for i,key in enumerate(groups)]
        key='growth-hud-request:'+str(scope[0])+':'+str(scope[2])+':'+r.backend.scope[1]
        row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone();saved=json.loads(row[0])if row else {}
        revision=max(saved.get('revision',0),status['requested_revision'])
        if not revision or saved.get('effects')!=ids:revision+=1
        q=dict(zip(('process_started','actor_key','actor_epoch','steam_id'),scope),revision=revision,observed_ms=status['read_ms'],effects=ids)
        result=client.hud_request(q)
        r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,canonical(dict(revision=revision,effects=ids,counts=values,status=result))))
        self.last_selection=self._selection(equipment) if equipment and ready and hands and result==0 else None
        if self.last_selection is not None:
            self.switch_cache=(r.backend.snapshot,selection[:-1],r.rules.db.total_changes,
                               r.store.db.total_changes,view,slots)
        self.latest.update(request_status=result,requested_counts=values,requested_effects=ids)
        self.latest.update(display_mode='held-items-per-hand',count_scope='current-confirmed-held-item',held_slots=hands,
            display_maximum=99,overflow='99-plus-per-hand',hand_resources_ready=ready)
        if not ready:self.latest['reason']='dedicated_hand_hud_resources_unavailable'
