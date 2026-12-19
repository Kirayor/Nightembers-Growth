"""Explicit, process-local Free Play test scope; never an expedition boundary.

The admission file pins a human-confirmed combat scene to an actual captured
load receipt and current native actor incarnation. It is not a general map
detector. Normal mode2 lifecycle handling is unchanged without this opt-in.
"""
import json
import ntpath
from pathlib import Path
import tomllib

from .backend import Unavailable,Stale
from .native_run import NativeRunIngress
from .protocol import Rejected,canonical
from .launch_origin import save_namespace


ACTOR_FIELDS=('actor','epoch','game_data','controller','container','handles')


def load_proof(path):
    data=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if (data.get('schema')!=1 or data.get('semantics')!='sandbox-test' or
        data.get('confirmation')!='operator-confirmed-live-test' or data.get('confirmed_scene')!='free-play-kaiden:m60_42_38_40'):
        raise Rejected('explicit_confirmed_sandbox_test_scope_required')
    entry=data['entry'];actor=data['actor_binding']
    if (entry.get('source_kind')!=16 or entry.get('kind')!=0 or entry.get('state')!=1 or entry.get('reason')!=0 or
        (entry.get('mode_before'),entry.get('mode_after'),entry.get('phase_before'),entry.get('phase_after'))!=(0,0,5,5) or
        not entry.get('call_id') or not entry.get('actor') or not entry.get('sequence') or
        any(type(actor.get(key)) is not int or actor[key]<=0 for key in ACTOR_FIELDS)):
        raise Rejected('sandbox_test_entry_or_actor_invalid')
    if not ntpath.isabs(data['package_path']):raise Rejected('sandbox_test_package_path_required')
    if 'marker_credit_test' in data:
        from .sandbox_marker_test import validate_plan
        validate_plan(data['marker_credit_test'])
    return data


class SandboxTestIngress(NativeRunIngress):
    def __init__(self,runtime,*,profile='vanilla',proof,reload=None):
        super().__init__(runtime,profile=profile)
        self.original_proof=load_proof(proof);self.proof=self.original_proof;self.reason='sandbox_test_scope_not_observed'
        self.reload=json.loads(Path(reload).read_text(encoding='utf-8-sig')) if reload is not None else None
        if self.reload is not None:validate_reload_confirmation(self.original_proof,self.reload)

    def _validate(self,packet):
        p=self.proof;r=self.r;entry=p['entry']
        if not packet['source_enabled'] or not packet['tracking'] or packet['source_lost'] or not packet['current_readable']:
            raise Unavailable('sandbox_test_source_unavailable')
        if (packet['process_started'],packet['epoch'],packet['steam_id'])!=(p['process_started'],p['lifecycle_epoch'],entry['steam_id']) or r.info['process_started']!=p['process_started']:
            raise Stale('sandbox_test_process_account_or_source_changed')
        if (packet['current_mode'],packet['current_phase'],packet['last_sequence'])!=(0,5,entry['sequence']):
            raise Stale('sandbox_test_load_or_mode_changed')
        actor=r.backend.client.actor_source();equipment=r.backend.client.equipment_source()
        if not actor['status'] or not actor['profile_valid'] or any(actor.get(key)!=p['actor_binding'][key] for key in ACTOR_FIELDS):
            raise Stale('sandbox_test_actor_incarnation_changed')
        if (not equipment['status'] or not equipment['hp_status'] or equipment['hp']<=0 or
            (equipment['actor'],equipment['actor_epoch'])!=(actor['actor'],actor['epoch'])):
            raise Unavailable('sandbox_test_actor_not_alive_or_equipment_unavailable')
        now=r.backend.client.uptime_ms()
        if any(not 0<=now-value<2500 for value in (packet['read_ms'],actor['read_ms'],equipment['read_ms'])):
            raise Unavailable('sandbox_test_observation_expired')

    def validate_current(self,packet):self._validate(packet)

    def poll(self):
        r=self.r;base=self.original_proof;client=r.backend.client;self.scope=None
        token=str(base['process_started'])+':'+str(base['lifecycle_epoch'])+':'+str(base['entry']['call_id'])
        scope_key='sandbox-test-scope:'+token;saved=self._get(scope_key)
        p=dict(base)
        if saved:
            if (saved['process_started'],saved['epoch'],saved['package_path'])!=(base['process_started'],base['lifecycle_epoch'],base['package_path']):
                raise Stale('sandbox_test_saved_scope_changed')
            p.update(entry=saved['entry'],actor_binding=saved['actor_binding'])
        packet=client.lifecycle_events();self.source_observed=bool(packet['source_enabled'] or packet['last_sequence'])
        confirmation=None
        if packet['last_sequence']!=p['entry']['sequence']:
            confirmation=self.reload
            if not saved or confirmation is None:raise Stale('sandbox_test_load_or_mode_changed')
            validate_reload_confirmation(base,confirmation)
            if (confirmation['previous_entry_sequence'],confirmation['entry']['sequence'],confirmation['run_id'])!=(p['entry']['sequence'],packet['last_sequence'],saved['run_id']):
                raise Stale('sandbox_test_reload_confirmation_not_current')
            if confirmation['entry']['sequence']!=p['entry']['sequence']+1:raise Stale('sandbox_test_reload_history_gap')
            p.update(entry=confirmation['entry'],actor_binding=confirmation['actor_binding'])
        if p['entry']!=base['entry']:p.pop('marker_credit_test',None)
        self.proof=p
        self._validate(packet)
        origin=client.launch_origin();namespace=save_namespace(origin,packet['process_started'],packet['steam_id'])
        if namespace['savefile']!='NightembersArenaLab.sl2':raise Rejected('sandbox_test_save_mismatch')
        packages=tomllib.loads(origin['config_text']).get('packages',[])
        normalize=lambda value:ntpath.normcase(ntpath.normpath(value))
        if len(packages)!=1 or normalize(packages[0].get('path',''))!=normalize(p['package_path']):
            raise Rejected('sandbox_test_package_mismatch')
        actual=client.lifecycle_events(p['entry']['sequence']-1)
        self._validate(actual)
        if actual['first_sequence']>p['entry']['sequence'] or actual['events']!=[p['entry']]:
            raise Stale('sandbox_test_actual_entry_receipt_mismatch')
        test_namespace=namespace['save_namespace']+'|sandbox-test:'+token
        if saved and (saved['account'],saved['save_namespace'],saved['test_namespace'])!=(namespace['account'],namespace['save_namespace'],test_namespace):
            raise Stale('sandbox_test_reload_namespace_changed')
        if confirmation:
            if p['actor_binding']['epoch']<=saved['actor_binding']['epoch']:raise Stale('sandbox_test_reload_actor_not_renewed')
            previous=client.lifecycle_events(saved['entry']['sequence']-1)
            if ((previous['process_started'],previous['epoch'],previous['last_sequence'])!=(p['process_started'],p['lifecycle_epoch'],p['entry']['sequence']) or
                previous['first_sequence']>saved['entry']['sequence'] or previous['events']!=[saved['entry'],p['entry']]):
                raise Stale('sandbox_test_reload_actual_history_mismatch')
            confirmation_key='sandbox-test-reload:'+token+':'+str(p['entry']['sequence'])
            plan=canonical(confirmation);prior=r.store.db.execute('SELECT body FROM meta WHERE key=?',(confirmation_key,)).fetchone()
            if prior and prior[0]!=plan:raise Rejected('sandbox_test_reload_confirmation_collision')
            self._put(confirmation_key,confirmation)
            selected=self.lifecycle.apply('continue',namespace['account'],test_namespace,confirmation_key,run_id=saved['run_id'])
        elif saved:
            selected=self.lifecycle.current(namespace['account'],test_namespace)
            if not selected or selected['run_id']!=saved['run_id']:raise Stale('sandbox_test_session_already_ended')
        else:selected=self.lifecycle.apply('start',namespace['account'],test_namespace,'sandbox-test-entry:'+token)
        if selected['state']!='active':raise Unavailable('sandbox_test_session_already_ended')
        binding={'run_id':selected['run_id'],'account':namespace['account'],'save_namespace':namespace['save_namespace'],
            'test_namespace':test_namespace,'semantics':'sandbox-test','confirmed_scene':p['confirmed_scene'],
            'map_evidence':'explicit human-confirmed scene plus staged map/event assets; no automatic map reader',
            'process_started':p['process_started'],'epoch':p['lifecycle_epoch'],'boundary_sequence':p['entry']['sequence'],
            'last_sequence':p['entry']['sequence'],'clock_origin_ms':base['entry']['observed_ms'],'clock_base':0,
            'creation_start_ms':base['entry']['entry_ms'],'fresh_call_id':None,'save_path':namespace['save_path'],'read_ms':actual['read_ms'],
            'actor_binding':p['actor_binding']}
        self._put(scope_key,dict(binding,entry=p['entry'],package_path=p['package_path']))
        self._session(binding);self.scope=binding;self.reason=None;return binding


def validate_reload_confirmation(proof,value):
    if (value.get('schema')!=1 or value.get('semantics')!='sandbox-test-reload' or
        value.get('confirmation')!='operator-confirmed-same-scene-reload' or value.get('confirmed_scene')!=proof['confirmed_scene']):
        raise Rejected('explicit_same_sandbox_reload_confirmation_required')
    if any(value.get(key)!=proof[key] for key in ('process_started','lifecycle_epoch','package_path')):
        raise Stale('sandbox_test_reload_original_scope_changed')
    entry=value['entry'];actor=value['actor_binding'];previous=value.get('previous_entry_sequence')
    if (type(previous)is not int or previous<proof['entry']['sequence'] or entry.get('sequence')!=previous+1 or
        entry.get('source_kind')!=16 or entry.get('kind')!=0 or entry.get('state')!=1 or entry.get('reason')!=0 or
        (entry.get('mode_before'),entry.get('mode_after'),entry.get('phase_before'),entry.get('phase_after'))!=(0,0,5,5) or
        entry.get('steam_id')!=proof['entry']['steam_id'] or not entry.get('call_id') or not entry.get('actor') or
        not 0<entry.get('entry_ms',0)<=entry.get('observed_ms',0) or
        any(type(actor.get(key))is not int or actor[key]<=0 for key in ACTOR_FIELDS) or
        not isinstance(value.get('run_id'),str) or not value['run_id'].startswith('run:')):
        raise Rejected('sandbox_test_reload_receipt_or_run_invalid')
