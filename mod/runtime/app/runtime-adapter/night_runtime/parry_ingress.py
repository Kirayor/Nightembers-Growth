"""The original accepted weapon counter feeds the existing growth reducer."""
import json

from .parry_observations import qualified
from .protocol import ROOT
from .team_revival import SharedRevivalIngress
from .kill_markers import project
from .backend import Stale


class NativeParryIngress(SharedRevivalIngress):
    kind=30
    state_prefix='native-weapon-parry:'

    def __init__(self,runtime):
        super().__init__(runtime)
        self.skills=tuple(json.loads((ROOT/'release-candidate-config.json').read_text(encoding='utf-8-sig'))
                          ['eventGrowthFamilies']['shield_parry_growth']['generationSkillIds'])
        self.reason=None

    def eligible(self,record):return qualified(record,self.skills) is not None

    def _finish(self,state,record,reason):
        self.reason=reason
        state.update(cursor=record['sequence'],pending=None);self._save(state)
        return 1

    def consume(self,limit=None):
        if self.peek() is None:return 0
        r=self.r;state=self._state();record=state['pending'];proof=qualified(record,self.skills)
        snapshot=r.backend.snapshot;actor=snapshot['actor'];equipment=r.observed_source.equipment
        # Run/actor boundaries remain fences. Equipment and time elapsed since
        # the successful counter are not evidence that the counter was lost.
        if (record['return_ms']<r.native_run.scope['clock_origin_ms'] or
            proof['actor_epoch']!=actor['epoch'] or proof['actor']!=equipment['actor']):
            self.reason='native_parry_run_or_actor_retired'
        else:
            inventory=proof['inventory']
            if not inventory:
                return self._finish(state,record,'native_parry_creation_capture_unavailable')
            frame=dict(actor=proof['actor'],handles=proof['handles'],selected_slots=proof['selected_slots'],
                       selected=[proof['handles'][i] for i in proof['selected_slots']])
            try:
                layout=project(r,inventory['items'],frame,inventory['creation_epoch'],hands_only=True)
            except Stale as exc:
                # Dropped/transferred identities cannot prove the old ownership
                # here. Retire this event rather than stall all future actions.
                return self._finish(state,record,str(exc))
            raw=next(i for i in inventory['items'] if i['handle']==proof['handle'])
            token='creation:native:'+str(r.info['process_started'])+':'+str(inventory['creation_epoch'])+':'+str(raw['creation_id'])
            item=r.ingress.ids.item_id(r.ingress.run,token)
            if item is None:
                # project has already proved this slot is ordinary equipment.
                # A vanilla parry must not block the managed gameplay stream.
                return self._finish(state,record,'native_parry_source_unmanaged')
            stamp=r.native_run.clock(record['return_ms'])
            key='parry:native:'+str(r.info['process_started'])+':'+str(record['entry']['thread'])+':'+str(record['call_id'])
            evidence='verified_hook' if r.backend.origin=='game' else 'replay'
            event=r.ingress.event('resource.changed',r.account,dict(resources={},binding_epoch=actor['binding_epoch'],**layout),
                                 time_ms=stamp,event_token=key+':equipment',actor_epoch=actor['epoch'],evidence=evidence)
            # Reduce the historical equipment and success together. The normal
            # loop restores current equipment before dispatching current effects.
            r.bridge.handle_event(event,defer_dispatch=True)
            r._bindings()
            r.ingress.verified_hooks=r.ingress.verified_hooks|{'parry.resolved'}
            r.backend.game_events=r.backend.game_events|{'parry.resolved'}
            normalized=dict(parry_id=key,success=True,success_verified=True,source_verified=True,
                source_kind='shield_parry_skill',resolution_kind='melee_parry',skill_id=proof['skill_id'],
                weapon_type=proof['weapon_type'],source_handle=proof['handle'],actor_epoch=actor['epoch'],
                binding_epoch=actor['binding_epoch'],held_slots=layout['parry_hands'],item_revision=r.ingress.ids.item(item)['revision'])
            event=r.ingress.shield_parry(r.account,token,normalized,time_ms=stamp,event_token=key,evidence=evidence,capture=record)
            r.bridge.handle_event(event,defer_dispatch=True);self.reason=None
        return self._finish(state,record,self.reason)
