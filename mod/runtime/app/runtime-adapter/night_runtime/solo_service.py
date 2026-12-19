"""Persistent single-player assembly: verified resident facts -> B -> native ack.

Running this module never installs a hook or launches a game. The built-in
resident provider is unavailable until an in-process semantic provider is bound.
"""
import argparse
import copy
import importlib.util
import json
import math
import struct
import sys
import threading
import time
from pathlib import Path

from .backend import Stale,Unavailable
from .bridge import Bridge
from .ingress import HookIngress
from .native_codec import NativeEffectCodec,FORMATS
from .native_pipe import NativePipeBackend,PipeClient
from .properties import observation as property_observation
from .protocol import ROOT,Contract,Rejected,actual_observation,canonical,ATTRIBUTES
from .store import Store
from .telemetry import TelemetryFeed,make_server
from .creation_receipts import CreationIngress
from .native_run import NativeRunIngress
from .observed_solo import ObservedSoloSource
from .kill_markers import MarkerIngress
from .flasks import FlaskIngress
from .growth_hud import GrowthHud
from .transfers import TransferIngress
from .growth_feedback import GrowthFeedback


def engine_consumption(value):
    if value is None:return None
    if not isinstance(value,dict):raise Unavailable('native_effect_consumption_invalid')
    result={}
    for key,name in (('hp_node_bits','hp_node_rate'),('physical_node_bits','physical_node_rate'),('hp_aggregate_bits','hp_aggregate_rate')):
        bits=value.get(key)
        if type(bits) is not int or not 0<=bits<=0xffffffff:raise Unavailable('native_effect_consumption_invalid')
        scalar=struct.unpack('<f',struct.pack('<I',bits))[0]
        if not math.isfinite(scalar):raise Unavailable('native_effect_consumption_nonfinite')
        result[name]=scalar
    if type(value.get('hp_status')) is not int or value['hp_status'] not in (0,1):raise Unavailable('native_effect_consumption_hp_invalid')
    if value['hp_status']:
        hp,maximum=value.get('hp'),value.get('max_hp')
        if type(hp) is not int or type(maximum) is not int or not 0<=hp<=maximum<=0x7fffffff or maximum<1:raise Unavailable('native_effect_consumption_hp_invalid')
        result.update(hp=hp,max_hp=maximum)
    else:result.update(hp=None,max_hp=None)
    return result


def load_codec(mapping=None,bundle=None,identity_resources=None):
    path=ROOT/'content-delivery/attachment_resources.py'
    spec=importlib.util.spec_from_file_location('nightembers_solo_attachment_content',path)
    content=importlib.util.module_from_spec(spec);spec.loader.exec_module(content)
    directory=ROOT/'content-delivery'
    def resource(name):return directory/name if (directory/name).is_file() else directory/'scratch'/name
    bundle=Path(bundle or resource('attachment-resources.json'))
    identity_resources=Path(identity_resources) if identity_resources is not None else directory/'identity-resources.json'
    if not identity_resources.is_file():
        if identity_resources!=directory/'identity-resources.json':raise Unavailable('complete_identity_resources_missing')
        identity_resources=None
    resources=content.load_attachment_resources(bundle)
    data=json.loads(Path(mapping or resource('native-content-map.json')).read_text(encoding='utf-8-sig'))
    resolver=content.resolve_attachment_resources
    if any(key.startswith('attachment.ordinary.') for key in resources['attachment_ids']):
        complete=directory/'complete_attachment_resources.py'
        if not complete.is_file():raise Unavailable('complete_attachment_content_resolver_missing')
        if str(directory) not in sys.path:sys.path.insert(0,str(directory))
        spec=importlib.util.spec_from_file_location('nightembers_complete_attachment_content',complete)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        resolver=module.resolve_complete_attachment_resources
    native_ordinary=None
    config=json.loads((ROOT/'release-candidate-config.json').read_text(encoding='utf-8-sig'))
    expansion=config.get('ordinaryNegativePolicy',{}).get('nativeExpansion',{})
    if expansion.get('catalog'):
        from .native_ordinary_profile import load_native_ordinary
        native_ordinary=load_native_ordinary(ROOT/('content-delivery/native-ordinary-catalog.json' if expansion['catalog']=='content-delivery/scratch/native-ordinary-20261108/native-ordinary-catalog.json' else expansion['catalog']),identity_resources=identity_resources)
    project_ids={v['attachment_id'] for v in native_ordinary.project_entries.values()} if native_ordinary is not None else set()
    codec=NativeEffectCodec(data,attachment_ids=resources['attachment_ids'],legacy_attachment_ids=resources['legacy_attachment_ids'],attachment_resolver=resolver,native_ordinary_resources=native_ordinary,project_native_ids=project_ids)
    codec.identity_resources_path=identity_resources;codec.attachment_bundle_path=bundle
    return codec


parent_pid=None
def connect_resident():
    sys.path.insert(0,str(ROOT/'reinforcement-flow'))
    from process_reader import process_info,ReadOnlyProcess,GameProcessUnavailable
    try:info=process_info()
    except GameProcessUnavailable as exc:raise Unavailable(str(exc)) from exc
    if parent_pid and info['pid']!=parent_pid:raise Unavailable('manager_parent_mismatch')
    process=ReadOnlyProcess(info['pid'],info['process_started'])
    try:
        name='\\\\.\\pipe\\Nightembers-Growth-ME3-'+str(info['pid'])+'-'+str(info['process_started'])
        return PipeClient(name,expected_server_pid=info['pid'],timeout_ms=500),process,info
    except BaseException:process.close();raise


def load_shield_classifier():
    path=ROOT/'content-delivery/parry_evidence.py'
    if not path.is_file():return None
    spec=importlib.util.spec_from_file_location('nightembers_solo_shield_reference',path)
    content=importlib.util.module_from_spec(spec);spec.loader.exec_module(content);return content.assess_candidate


class ResidentBackend(NativePipeBackend):
    def __init__(self,store,codec,*,origin='game'):
        super().__init__(store,None,None,{},resolver=codec,observer=self._observe)
        self.origin=origin;self.snapshot=None;self.lease_until=0;self.ids=None;self.scope=None
        self.codec=codec;self.reason='resident_not_connected';self.refresher=None
        self.semantic_admitted=False

    def fresh(self):
        return bool(self.client and self.process and self.process.alive() and self.snapshot and time.monotonic()<self.lease_until)

    def context(self,run,player):
        if self.refresher:self.refresher()
        if not self.fresh():raise Unavailable(self.reason if not self.snapshot else 'resident_observation_expired')
        if not self.semantic_admitted:raise Unavailable('read_only_native_source_has_no_execution_binding')
        result=super().context(run,player);raw=self.snapshot.get('properties')
        result['run_to_uptime_ms']=self.snapshot['run_to_uptime_ms']
        if raw and raw.get('actor')==result['actor_key'] and raw.get('epoch')==result['actor_epoch'] and raw.get('stale') is False:
            result['properties']=copy.deepcopy(raw)
        return result

    def _fields(self,raw):
        if not isinstance(raw,list):raise Unavailable('native_active_effect_fields_not_observed')
        inverse={}
        for name,descriptor in self.codec.mapping['fields'].items():
            fmt=descriptor.get('format')
            if fmt in FORMATS and descriptor.get('bits') is None:
                inverse.setdefault((descriptor['offset'],FORMATS[fmt][0]),[]).append((name,fmt))
        result={}
        for field in raw:
            candidates=inverse.get((field.get('offset'),field.get('format')),[])
            if len(candidates)!=1:raise Unavailable('native_active_effect_field_mapping_unavailable')
            name,fmt=candidates[0];width=struct.calcsize(fmt)
            result[name]=struct.unpack('<'+fmt,int(field['bits']).to_bytes(4,'little')[:width])[0]
        canonical(result);return result

    def _observe(self,run,player):
        if not self.fresh() or (run,player)!=self.scope:raise Unavailable('resident_observation_expired_or_scope_changed')
        current=self.snapshot;binding=self.bindings[(run,player)]
        properties=self.client.properties(binding['actor_key'])
        valid=not properties.get('stale') and (properties.get('actor'),properties.get('epoch'))==(binding['actor_key'],binding['actor_epoch'])
        result=property_observation(properties if valid else {})
        # Explicit provider observations may include independently verified paths
        # absent from the property cache. No values come from B projections.
        if 'observation' in current:
            raw=current['observation'];verified=actual_observation(raw,verified=True)
            for category in ('actual_attributes','resources','ailments'):
                for name in raw.get(category,{}):result[category][name]=verified[category][name]
        selected=current.get('selected_handle')
        result['selected_item']=self.ids.selected(selected,binding['actor_epoch']) if type(selected) is int else {'item':None,'reason':'selected_equipment_identity_unverified'}
        if result['selected_item'].get('owner') not in (None,player):result['selected_item']={'item':None,'reason':'selected_item_owner_changed'}
        result['actor_epoch']=binding['actor_epoch'];result['binding_epoch']=current['actor']['binding_epoch']
        result['scene_id']=current['scene']
        if result['selected_item'].get('item') is not None:
            result['selected_item'].update(actor_epoch=binding['actor_epoch'],binding_epoch=current['actor']['binding_epoch'],scene_id=current['scene'])
        result['active_effects']=None;result['active_effects_reason']='native_activation_snapshot_unavailable'
        raw=current.get('active_effects')
        if isinstance(raw,list):
            effects=[]
            try:
                for effect in raw:
                    source=self.logical_source(effect['source_key'],run,player);resource=self._resource(source)
                    if not resource or effect.get('native_id')!=resource['template_ids'][0]:raise Unavailable('native_active_template_identity_unverified')
                    scalar=current['actor'].get('production_candidate') is True
                    general=current['actor'].get('general_effects_verified') is True
                    configured=general and effect.get('verification_scope')=='owned-template-row' and effect.get('template_row_verified') is True and effect.get('configured_filters_verified') is True
                    filters=copy.deepcopy(resource.get('filters',{})) if configured else ({} if scalar and not general else None)
                    effects.append({'source_key':source,'logical_key':source,'fields':self._fields(effect['fields']),
                                    'filters':filters,'filters_reason':None if filters is not None else 'native_effect_conditions_not_observed','origin':self.origin,
                                    'verification_scope':effect.get('verification_scope'),
                                    'configured_filters_verified':configured,'condition_activation_verified':False,
                                    'node_getter_offsets':effect.get('node_getter_offsets',[]) if configured else [],
                                    'resource_cache_refresh_verified':configured and effect.get('resource_cache_refresh_verified') is True,
                                    'engine_consumption':engine_consumption(effect.get('engine_consumption'))})
                result['active_effects']=effects;result['active_effects_reason']=None
            except (KeyError,ValueError,TypeError,AttributeError,Unavailable) as exc:result['active_effects_reason']=str(exc)
        return result

    def _resource(self,source):
        key=source.replace(':','.',1)
        if source.startswith('positive:') and source[9:].isdecimal():key='positive.'+source[9:].zfill(2)
        return self.codec.mapping.get('resources',{}).get(key)

    def _present(self,intent,observed,binding):
        if intent.get('expected',{}).get('actor_epoch',binding['actor_epoch'])!=binding['actor_epoch']:return False
        if intent['kind']=='effect.upsert':
            for effect in observed.get('active_effects') or []:
                if effect['source_key']!=intent['source_key']:continue
                fields=intent['payload'].get('fields',{})
                expected={name:struct.unpack('<'+self.codec.mapping['fields'][name]['format'],struct.pack('<'+self.codec.mapping['fields'][name]['format'],value))[0] for name,value in fields.items()}
                return effect['fields']==expected and effect['filters']==intent['payload'].get('filters',{})
        if intent['kind']=='attachment.replace':
            try:
                wire=self.codec(intent,binding);after=list(struct.unpack('<IIQII3i3i',wire)[-3:])
                item=binding['items'][intent['item']]
                verified=(binding.get('attachment_refresh_verified') is True or
                          binding.get('attachment_identity_only') is True and item.get('identity_cache_verified') is True)
                return item['attach_slots']==after and verified
            except (Unavailable,Stale,KeyError,ValueError):return False
        return False

    def execute(self,intent,context):
        if intent['kind']=='attachment.replace' and context.get('attachment_identity_only') is True:
            item=context.get('items',{}).get(intent.get('item'),{})
            if (item.get('identity_cache_verified') is True and not intent['payload'].get('native_ordinary')
                    and not item.get('native_ordinary_projection')
                    and not any(slot in self.codec.project_native_ids for slot in item.get('attach_slots') or [])
                    and self._present(intent,{},context)):
                return dict(verified=True,origin=self.origin,run=intent['run'],player=intent['player'],
                    actor_epoch=context['actor_epoch'],observed=dict(verification_scope='listener_free_identity_cache',
                    attachment_identity_verified=True,cache_readback_only=True,item_key=item['item_key'],attach_slots=list(item['attach_slots'])))
        return super().execute(intent,context)

    def reconcile(self,intent):
        try:
            context=self.context(intent['run'],intent['player'])
            row=self.store.db.execute('SELECT body FROM meta WHERE key=?',('native-ticket:'+str(self.process.started)+':'+intent['id'],)).fetchone()
            if not row:
                if intent['kind']=='attachment.replace':
                    prior=self.store.db.execute("SELECT ack FROM intents WHERE id=? AND state='complete'",(intent['id'],)).fetchone()
                    if prior and prior[0]:
                        ack=json.loads(prior[0])
                        if (ack.get('status') in ('applied','already_applied') and
                                (ack.get('observed') or {}).get('cache_readback_only') and self._present(intent,{},context)):
                            return dict(verified=True,origin=self.origin,run=intent['run'],player=intent['player'],
                                actor_epoch=context['actor_epoch'],observed=ack['observed'])
                return None
            if intent['kind'] in ('effect.upsert','attachment.replace') and not self._present(intent,self._observe(intent['run'],intent['player']),context):return None
            return self._receipt(intent,context,self.client.poll(int(row[0])))
        except (Unavailable,Stale,OSError,KeyError,ValueError):return None

    def capabilities(self,contract):
        observed=self.fresh();ready=observed and self.semantic_admitted
        if ready:
            try:ready=self.client.info()['proof_flags']==63
            except (OSError,RuntimeError,ValueError):ready=False
        actor=self.snapshot['actor'] if ready else {};attributes=self.snapshot.get('observation',{}).get('actual_attributes',{}) if ready else {}
        return {'callable':ready,'native_effects':ready and actor.get('legacy_output_suppressed') is True and actor.get('isolated_effects') is True,'actor_isolated_effects':ready and actor.get('isolated_effects') is True,
                'attachment_replace':ready and (actor.get('attachment_refresh_verified') is True or actor.get('attachment_identity_only') is True) and actor.get('legacy_listeners_suppressed') is True,
                'actual_attributes':ready and all(type(attributes.get(name)) is int and 0<=attributes[name]<=999 for name in ATTRIBUTES),
                'events':{name:{'available':observed and name in self.game_events,'reason':None if observed and name in self.game_events else 'verified_game_hook_unavailable'} for name in contract.spec['event']['types']}}

    def disconnect(self):
        if self.client:self.client.close()
        if self.process:self.process.close()
        self.client=self.process=self.snapshot=None;self.bindings.clear();self.lease_until=0;self.scope=None
        self.semantic_admitted=False

    def close(self):self.disconnect();return {'cleanup':'explicit_runtime_stop_required'}


class SoloRuntime:
    def __init__(self,store,rules,codec,*,connector=connect_resident,feed=None,origin='game',profile='vanilla',sandbox_test_proof=None,sandbox_test_reload=None):
        previous=store.db.execute("SELECT body FROM meta WHERE key='solo-origin'").fetchone()
        if previous and previous[0]!=origin:raise Rejected('solo_databases_cannot_mix_game_and_replay')
        store.db.execute("INSERT OR IGNORE INTO meta VALUES('solo-origin',?)",(origin,))
        self.store,self.rules,self.connector=store,rules,connector;self.feed=feed or TelemetryFeed()
        self.backend=ResidentBackend(store,codec,origin=origin);self.bridge=Bridge(store,rules,self.backend)
        self.ingress=HookIngress(self.bridge.identities,self.bridge.contract,origin=origin,shield_classifier=load_shield_classifier())
        self.backend.ids=self.bridge.identities;self.info=None;self.cursor=0;self.cursor_key=None;self.stopped=False
        self.last_binding=None;self.last_result=None;self.diagnostics=[];self.connection_count=0
        self.provider_epoch=None;self.session_identity=None;self.needs_clock_fence=True;self.backend.refresher=self._refresh
        self.creation_ingress=CreationIngress(self)
        self.native_run=NativeRunIngress(self,profile=profile) if origin=='game' else None
        if sandbox_test_reload is not None and sandbox_test_proof is None:raise Rejected('sandbox_reload_requires_original_proof')
        if sandbox_test_proof is not None:
            if origin!='game':raise Rejected('sandbox_test_requires_actual_game_source')
            from .sandbox_test import SandboxTestIngress
            self.native_run=SandboxTestIngress(self,profile=profile,proof=sandbox_test_proof,reload=sandbox_test_reload)
        self.native_run_reason=None
        self.session_semantics='sandbox-test' if sandbox_test_proof is not None else 'expedition' if origin=='game' else 'replay'
        self.observed_source=ObservedSoloSource(self);self.source_only=False
        if sandbox_test_proof is not None:
            from .legacy_samples import LegacyObservedSoloSource
            self.observed_source=LegacyObservedSoloSource(self)
        self.marker_ingress=MarkerIngress(self)
        self.flask_ingress=FlaskIngress(self)
        from .rune_proc import RuneProcIngress
        self.rune_proc_ingress=RuneProcIngress(self)
        from .native_growth import NativeGrowthIngress
        self.native_growth_ingress=NativeGrowthIngress(self)
        from .team_revival import SharedRevivalIngress
        self.revival_ingress=SharedRevivalIngress(self)
        from .parry_ingress import NativeParryIngress
        self.parry_ingress=NativeParryIngress(self)
        self.growth_hud=GrowthHud(self)
        self.transfer_ingress=TransferIngress(self)
        from .combo import ComboIngress
        self.combo_ingress=ComboIngress(self)
        from .backlash import BacklashIngress
        self.backlash_ingress=BacklashIngress(self)
        from .inventory_checkpoint import InventoryCheckpoint
        self.inventory_checkpoint=InventoryCheckpoint(self)
        self.growth_feedback=GrowthFeedback(self)

    def _refresh(self):
        try:
            if not self.backend.client or not self.backend.process:raise Unavailable('resident_not_connected')
            packet=self.backend.client.runtime_packet(self.cursor)
            if self.cursor<packet['first_sequence']-1:raise Unavailable('semantic_event_history_gap_requires_verified_resync')
            session=(packet.get('snapshot') or {}).get('session',{})
            identity=tuple(session.get(key) for key in ('session_token','party_token','account'))
            if self.native_run and self.native_run.source_observed:
                scope=self.native_run.scope
                if not scope:raise Unavailable(self.native_run_reason or 'native_run_binding_unavailable')
                life=self.backend.client.lifecycle_events(scope['last_sequence'])
                self.native_run.validate_current(life)
                identity=('session:'+scope['run_id'],'party:'+scope['run_id'],scope['account'])
            if self.source_only:packet=self.observed_source.read(creation_history=False)
            if packet['epoch']!=self.provider_epoch or identity!=self.session_identity:raise Stale('native_runtime_scope_changed')
            scope_ms=life['read_ms'] if self.native_run and self.native_run.source_observed else None
            self._snapshot(packet,observed=self.source_only,verified_scope_ms=scope_ms)
        except (OSError,RuntimeError,ValueError,KeyError,TypeError):
            self.backend.snapshot=None;self.backend.bindings.clear();raise

    def _unknown(self,status,reason):
        self.last_binding=None;self.needs_clock_fence=True
        self.backend.snapshot=None;self.backend.bindings.clear();self.backend.reason=reason
        self.ingress.ids.bindings.clear();self.ingress.held.clear()
        return self.feed.publish({'v':1,'origin':self.backend.origin,'status':status,'reason':reason,'session_semantics':self.session_semantics,'run':self.ingress.run,
            'player':self.ingress.players.get(getattr(self,'account',None)),**actual_observation(None,reason=reason),
            'selected_item':{'item':None,'reason':reason},'active_effects':None,'active_effects_reason':reason,
            'actor_epoch':None,'binding_epoch':None,'weapons':None,'family_growth':None,'family_growth_events':None,'planned_effects':None,
            'native_startup':None,
            'growth_scope':None,'item_growth':None,'family_benefits':None,
            'inventory_recovery':dict(self.inventory_checkpoint.latest,current_binding_verified=False),
            'capabilities':self.backend.capabilities(self.bridge.contract),'runtime':{'connections':self.connection_count,'cursor':self.cursor,
                'native_run_reason':self.native_run_reason,'diagnostics':self.diagnostics[-8:]}})

    def _snapshot(self,packet,*,observed=False,verified_scope_ms=None):
        expected=1 if self.backend.origin=='game' else 2
        if observed:
            if packet is not self.observed_source.packet or not self.native_run or not self.native_run.scope:raise Unavailable('native_observed_source_required')
        elif packet['state']!=1 or packet['proofs']!=63:raise Unavailable('verified_native_semantic_provider_not_bound')
        if packet['origin']!=expected:raise Unavailable('resident_origin_not_'+self.backend.origin)
        snapshot=copy.deepcopy(packet['snapshot']);age=packet['uptime_ms']-packet['snapshot_at_ms']
        if not snapshot or not 0<=age<2500:raise Unavailable('resident_observation_expired')
        managed=self.native_run.scope if self.native_run else None
        if managed:
            if verified_scope_ms is None:
                scope_fresh=0<=packet['uptime_ms']-managed['read_ms']<2500
            else:
                scope_fresh=abs(packet['uptime_ms']-verified_scope_ms)<2500
            if not scope_fresh:raise Unavailable('native_run_observation_expired')
            token='session:'+managed['run_id'];party='party:'+managed['run_id']
            snapshot['session']={'session_token':token,'party_token':party,'account':managed['account'],'profile':self.native_run.profile,
                                 'event_token':'managed-session-start','time_ms':0}
            snapshot['run_ms']=self.native_run.clock(packet['uptime_ms'])
            if snapshot.get('creation_source'):
                snapshot['creation_source'].update(session_token=token,party_token=party,account=managed['account'])
        session=snapshot['session'];self.account=session['account']
        hooks=snapshot['verified_events']
        if not isinstance(hooks,list) or any(name not in self.bridge.contract.spec['event']['types'] for name in hooks) or 'session.start' not in hooks:
            raise Rejected('verified_native_event_manifest_invalid')
        actor=snapshot['actor']
        if any(type(actor.get(key)) is not int or actor[key]<=0 for key in ('key','epoch','binding_epoch')) or type(actor.get('team_actor_slot')) is not int or actor['team_actor_slot']!=0:
            raise Rejected('verified_single_actor_binding_unavailable')
        if any(key in actor and type(actor[key]) is not bool for key in ('legacy_output_suppressed','isolated_effects','attachment_refresh_verified','attachment_identity_only','legacy_listeners_suppressed','production_candidate','general_effects_verified','native_ordinary_verified')):
            raise Rejected('native_actor_proof_flags_must_be_boolean')
        if session['profile'] not in self.bridge.contract.config['delivery']['profiles']:raise Rejected('unknown_solo_profile')
        if type(snapshot.get('run_ms')) is not int or snapshot['run_ms']<0:raise Rejected('native_run_clock_unavailable')
        snapshot['run_to_uptime_ms']=packet['uptime_ms']-snapshot['run_ms']
        if 'properties' in snapshot:
            raw=snapshot['properties'];fields=raw.get('values',[])
            if len(fields)!=37 or any(type(f.get('status')) is not int or f['status'] not in (0,1) or type(f.get('bits')) is not int or not 0<=f['bits']<2**32 or (f['status'] and f.get('format') not in range(1,8)) for f in fields):
                raise Rejected('native_cached_property_frame_invalid')
        if self.ingress.shield_classifier is None:hooks=[name for name in hooks if name!='parry.resolved']
        if managed and callable(getattr(self.backend.client,'grace_counter',None)):
            hooks=list(hooks)+['grace.counter']
        self.ingress.verified_hooks=frozenset(hooks);self.backend.game_events=frozenset(hooks)
        evidence='verified_hook' if self.backend.origin=='game' else 'replay'
        self.ingress.start(session['session_token'],session['party_token'],[self.account],evidence=evidence,
                           domain_run_id=managed['run_id'] if managed else None)
        self.backend.scope=(self.ingress.run,self.ingress.players[self.account]);self.backend.snapshot=copy.deepcopy(snapshot)
        self.backend.semantic_admitted=not observed or self.observed_source.execution_bound(snapshot)
        if 'properties' in self.backend.snapshot:
            raw=self.backend.snapshot['properties'];stamp=raw.get('uptime_ms')
            raw['stale']=type(stamp) is not int or not 0<=packet['uptime_ms']-stamp<2500
        self.backend.lease_until=time.monotonic()+(2500-age)/1000;self.backend.reason=None
        # Bridge may reuse a durable session event without calling this fresh
        # rules instance. Load the selected persisted run before equipment
        # guards inspect its basis; missing rule state must fail explicitly.
        if self.source_only:self.rules.snapshot(*self.backend.scope)
        self._bindings()
        event=self.ingress.event('session.start',self.account,{'profile':session['profile'],'players':[self.backend.scope[1]]},
            time_ms=session['time_ms'],event_token=session['event_token'],evidence=evidence)
        if not self.store.db.execute('SELECT 1 FROM events WHERE id=?',(event['id'],)).fetchone():self.bridge.handle_event(event)
        # Fence old one-shot actions once on initial/recovered delivery. Normal
        # polling latency must not turn every live event into historical replay.
        if self.needs_clock_fence:
            clock=snapshot['run_ms'];row=self.store.db.execute('SELECT body FROM meta WHERE key=?',('run-clock:'+self.ingress.run,)).fetchone()
            self.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',('run-clock:'+self.ingress.run,str(max(clock,int(row[0]) if row else 0))))
            self.needs_clock_fence=False
        return snapshot

    def _bindings(self):
        snapshot=self.backend.snapshot
        if not snapshot:return
        run,player=self.backend.scope;actor=snapshot['actor'];ids=self.ingress.ids
        ids.transition(self.info['process_started'],snapshot['scene']);ids.bindings.clear();items={};held={}
        binding={'evidence':'verified_hook','actor_key':actor['key'],'actor_epoch':actor['epoch'],'team_actor_slot':0,'items':items}
        for key in ('native_source','legacy_output_suppressed','isolated_effects','attachment_refresh_verified','attachment_identity_only','legacy_listeners_suppressed','production_candidate','general_effects_verified','native_ordinary_verified'):
            if key in actor:binding[key]=actor[key]
        for raw in snapshot.get('items',[]):
            item=ids.item_id(run,raw['token'])
            if not item:continue
            current=ids.item(item)
            if current.get('owner')!=player or current.get('revision')!=raw.get('item_revision') or current.get('definition')!=raw.get('definition'):continue
            if type(raw.get('handle')) is not int or not 0<=raw['handle']<2**32:raise Rejected('native_item_handle_invalid')
            if type(raw.get('address')) is int and 0x10000<=raw['address']<0x800000000000:ids.bind(item,handle=raw['handle'],address=raw['address'],actor_epoch=actor['epoch'])
            hand=raw.get('held_hand')
            if hand in ('left','right'):held[(player,hand)]=item
            key=ids.native_key(item)
            if raw.get('item_key')!=key:
                self.diagnostics.append({'reason':'native_item_journal_key_not_bound','item':item,'required_item_key':key});continue
            items[item]={'evidence':'verified_hook','domain_item':item,'item_key_origin':'identity_journal','owner':player,'actor_epoch':actor['epoch'],
                'item_key':key,'handle':raw['handle'],'definition':raw['definition'],'item_revision':raw['item_revision'],'attach_slots':copy.deepcopy(raw.get('attach_slots')),
                'identity_cache_verified':raw.get('identity_cache_verified') is True}
        if self.source_only:
            try:
                projection=self.observed_source.equipment_snapshot(snapshot)
                binding['equipment_scope_verified']=True
                if hasattr(self.rules,'removal_subset') and actor.get('production_candidate') is True:
                    binding['removal_subset_verified']=self.rules.removal_subset(
                        player,projection,self.observed_source.equipment_evidence)
                if actor.get('production_candidate') is True:
                    basis=self.rules.state['players'].get(player,{})
                    binding['equipment_projection_matches']=(basis.get('equipment_slots')==projection['equipment_slots'] and
                        {hand:basis.get('slots',{}).get(hand) for hand in ('left','right')}==projection['held_slots'])
            except (Unavailable,Stale):
                binding['equipment_scope_verified']=False
                binding['equipment_projection_matches']=False
            partial=getattr(self.observed_source,'partial_equipment_execution_verified',None)
            binding['equipment_partial_test_basis_verified']=False
            if partial and not binding.get('equipment_projection_matches'):
                try:binding['equipment_partial_test_basis_verified']=partial(snapshot,binding)
                except (Unavailable,Stale):pass
        self.ingress.held=held;self.backend.bindings={(run,player):binding};self.diagnostics=self.diagnostics[-8:]

    def _event(self,fact):
        kind=fact['type']
        if kind not in self.ingress.verified_hooks:raise Rejected('verified_event_hook_unavailable')
        if fact.get('account',self.account)!=self.account:raise Rejected('solo_event_account_changed')
        evidence='verified_hook' if self.backend.origin=='game' else 'replay'
        options={'time_ms':fact['time_ms'],'event_token':fact['event_token'],'evidence':evidence}
        if kind=='enemy.defeated':event=self.ingress.enemy_defeated(self.account,fact['credit'],**options)
        elif kind=='parry.resolved':event=self.ingress.shield_parry(self.account,fact['item_token'],fact['proof'],**options)
        else:
            options.update({key:fact[key] for key in ('item_token','expected_item_revision','actor_epoch') if key in fact})
            event=self.ingress.event(kind,self.account,fact['payload'],**options)
        self._bindings();result=self.bridge.handle_event(event)
        self.last_result={'event_id':event['id'],'status':result.get('status'),'acks':result.get('acks',[])}
        return result

    def _resume(self,now_ms,*,only_bound=False,only_removals=False):
        from .effect_cleanup import resume
        return resume(self,now_ms,only_bound=only_bound,only_removals=only_removals)

    def step(self):
        from .shared_native_loop import SharedWaiting
        if self.stopped:return self.feed.snapshot()
        try:
            if not self.backend.client:
                self.backend.client,self.backend.process,self.info=self.connector();self.connection_count+=1;self.last_binding=None;self.needs_clock_fence=True
            if not self.backend.process.alive():raise Stale('original_native_host_process_exited')
            if self.native_run:
                try:self.native_run.poll();self.native_run_reason=None
                except Unavailable as exc:self.native_run_reason=str(exc)
                if self.native_run.source_observed and self.native_run_reason:raise Unavailable(self.native_run_reason)
            from .team_growth_handover import fence
            held=fence(self.store,self.ingress.run)
            shared=getattr(self,'shared_loop',None)
            if shared:shared.pump()
            if held and not shared:
                return dict(status='paused',reason='team_growth_handover_stopped',handover=held,gameplay_authorized=False)
            packet=self.backend.client.runtime_packet(self.cursor if self.cursor_key else 0)
            key='solo-cursor:'+self.backend.origin+':'+str(self.info['process_started'])+':'+str(packet['epoch'])
            if key!=self.cursor_key:
                self.needs_clock_fence=True
                row=self.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
                self.cursor=int(row[0]) if row else packet['first_sequence']-packet['overwritten']-1
                self.cursor_key=key;packet=self.backend.client.runtime_packet(self.cursor)
            elif not (self.native_run and self.native_run.scope) and self.session_identity and packet.get('snapshot') and tuple(packet['snapshot']['session'][k] for k in ('session_token','party_token','account'))!=self.session_identity:
                raise Stale('native_session_changed_without_provider_epoch')
            if self.cursor<packet['first_sequence']-1:raise Unavailable('semantic_event_history_gap_requires_verified_resync')
            self.source_only=bool(self.native_run and self.native_run.scope and (packet['state']!=1 or packet['proofs']!=63))
            if self.source_only:packet=self.observed_source.read()
            snapshot=self._snapshot(packet,observed=self.source_only);provider_epoch=packet['epoch'];self.provider_epoch=provider_epoch
            self.session_identity=tuple(snapshot['session'][key] for key in ('session_token','party_token','account'))
            if shared:self.last_result=dict(acks=shared.reconcile())
            for _ in range(64):
                for record in packet['events']:
                    if record['sequence']!=self.cursor+1:raise Rejected('semantic_event_sequence_gap')
                    self._event(record['event']);self.cursor=record['sequence']
                    self.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(self.cursor_key,str(self.cursor)))
                if len(packet['events'])<4:break
                packet=self.backend.client.runtime_packet(self.cursor)
                if packet['epoch']!=provider_epoch:raise Stale('native_provider_epoch_changed')
                if self.cursor<packet['first_sequence']-1:raise Unavailable('semantic_event_history_gap_requires_verified_resync')
                snapshot=self._snapshot(packet)
            else:raise Unavailable('semantic_backlog_exceeds_bounded_service_step')
            if self.source_only and self.transfer_ingress.consume():
                packet=self.observed_source.read();snapshot=self._snapshot(packet,observed=True)
            if self.source_only:self._observed_equipment_events(snapshot['run_ms'],pending_only=True)
            self.creation_ingress.consume(snapshot)
            if self.backend.snapshot is None:raise Unavailable('native_binding_lost_during_dispatch')
            if self.source_only:
                from .rune_proc import consume_action_sources
                try:self.growth_hud.refresh_selection(self.observed_source.equipment)
                except Exception as exc:self.growth_hud.latest={'status':'unavailable','reason':str(exc)}
                consume_action_sources(self)
            if self.source_only:self.marker_ingress.consume()
            if self.source_only:
                self.observed_source.refresh_bindings(self.backend.snapshot);self._bindings()
                # A confirmed selected item's hand is an independent fact.
                # Unknown backup identity must not hide it from B's held state.
                self._observed_equipment_events(snapshot['run_ms'])
                equipment_snapshot=None
                try:equipment_snapshot=self.observed_source.equipment_snapshot(self.backend.snapshot)
                except (Unavailable,Stale) as exc:self.diagnostics.append({'reason':str(exc),'scope':'equipment_snapshot'})
                known_view=None
                observer=getattr(self.observed_source,'known_equipment_snapshot',None)
                if observer:
                    try:known_view=observer(self.backend.snapshot)
                    except (Unavailable,Stale) as exc:self.diagnostics.append({'reason':str(exc),'scope':'known_equipment'})
            state=snapshot.get('state_receipt')
            partial_presence=(self.source_only and equipment_snapshot is None and known_view is not None and
                getattr(self.rules,'EQUIPMENT_PRESENCE_VERSION',0)==1)
            if self.source_only and equipment_snapshot is None and not partial_presence:state=None
            if state and 'resource.changed' in self.ingress.verified_hooks:
                actual=snapshot.get('observation',{});resources=actual.get('resources',{})
                values={}
                for name,value in resources.items():
                    if isinstance(value,dict):
                        if type(value.get('current')) is int:
                            # The engine permits negative stamina. B's input
                            # contract permits None, which clears the old fact.
                            values[name]=value['current'] if value['current']>=0 else None
                        elif value.get('current')is None:values[name]=None
                        if name!='runes' and type(value.get('maximum')) is int:values['max_'+name]=value['maximum']
                payload={'resources':values,'binding_epoch':snapshot['actor']['binding_epoch']}
                if self.source_only:values.setdefault('runes',None)
                if self.source_only and equipment_snapshot is not None:payload.update(equipment_snapshot)
                elif partial_presence:
                    payload['equipment_presence']=known_view['equipment_presence']
                    self.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',
                        ('known-equipment-basis:'+self.ingress.run,canonical(known_view)))
                if actual.get('actual_attributes') is not None:payload['actual_attributes']=actual['actual_attributes']
                if snapshot.get('attributes_without_nightembers') is not None:payload['attributes_without_nightembers']=snapshot['attributes_without_nightembers']
                self._event({'type':'resource.changed','time_ms':snapshot['run_ms'],'event_token':state,'actor_epoch':snapshot['actor']['epoch'],'payload':payload})
                if self.source_only:
                    self.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',
                        ('observed-equipment-source:'+self.ingress.run,canonical({'event_token':state,
                         'source':self.observed_source.equipment_evidence if equipment_snapshot is not None else known_view})))
            basis=self.backend.bindings.get(self.backend.scope,{})
            if self.source_only and state and 'resource.changed' in self.ingress.verified_hooks:self.combo_ingress.consume(snapshot)
            if self.source_only and state and 'resource.changed' in self.ingress.verified_hooks:self.backlash_ingress.consume(snapshot)
            from .grace_counter import consume as consume_grace_counter
            consume_grace_counter(self,snapshot)
            if 'tick' in self.ingress.verified_hooks:
                clock=self.store.db.execute('SELECT body FROM meta WHERE key=?',('run-clock:'+self.ingress.run,)).fetchone()
                tick_ms=max(snapshot['run_ms'],int(clock[0]) if clock else 0)
                tick_payload={}
                if getattr(self,'invite_rescue',None) and not shared:
                    tick_payload['invite_rescue_expiries_ms']=self.invite_rescue.poll(self,tick_ms)
                    # No growth handoff in the personal growth baseline.
                self._event({'type':'tick','time_ms':tick_ms,'event_token':'clock:'+str(packet['epoch'])+':'+str(tick_ms),
                             'actor_epoch':snapshot['actor']['epoch'],'payload':tick_payload})
            basis=self.backend.bindings.get(self.backend.scope,{})
            fingerprint=canonical({'actor':snapshot['actor'],'items':snapshot.get('items',[]),'bound_items':basis.get('items',{}),
                'equipment_basis':{key:basis.get(key)for key in ('equipment_scope_verified','equipment_projection_matches','equipment_partial_test_basis_verified')}})
            restored = self.backend.semantic_admitted and not getattr(self,'_had_execution',False)
            self._had_execution = self.backend.semantic_admitted
            if fingerprint!=self.last_binding:
                if not shared:self._resume(snapshot['run_ms'])
                self.last_binding=fingerprint
                self.next_binding_retry=time.monotonic()+1
            elif not shared and (restored or time.monotonic()>=self.next_binding_retry):
                self.next_binding_retry=time.monotonic()+1
                self._resume(snapshot['run_ms'],only_bound=True)
            elif not shared and time.monotonic()>=getattr(self,'_next_removal_retry',0):
                self._next_removal_retry=time.monotonic()+0.2
                self._resume(snapshot['run_ms'],only_removals=True)
            if shared:self.last_result=dict(acks=shared.reconcile())
            try:self.growth_feedback.poll()
            except Exception as exc:self.growth_feedback.latest={'status':'unavailable','reason':str(exc)}
            try:self.growth_hud.reconcile()
            except Exception as exc:self.growth_hud.latest={'status':'unavailable','reason':str(exc)}
            value=self.bridge.telemetry(*self.backend.scope)
            current_items=self.backend.bindings.get(self.backend.scope,{}).get('items',{})
            sync={}
            for item,raw_ack in self.store.db.execute("""SELECT substr(h.source,12),i.ack
                    FROM source_heads h JOIN intents i ON i.id=h.intent
                    WHERE h.run=? AND h.player=? AND h.source LIKE 'attachment:%'""",self.backend.scope):
                held=self.rules.state.get('weapons',{}).get(item,{})
                if held.get('owner')!=self.backend.scope[1]:continue
                ack=json.loads(raw_ack) if raw_ack else {}
                actual=current_items.get(item,{}).get('attach_slots')
                confirmed=(ack.get('observed') or {}).get('attach_slots')
                sync[item]=dict(status='confirmed' if actual is not None and actual==confirmed
                    and ack.get('status') in ('applied','already_applied') else 'pending',
                    observed_slots=actual)
            value['weapon_attachment_sync']=sync
            if getattr(self,'invite_rescue',None):value['invite_rescue_sync']=self.invite_rescue.status
            if getattr(self,'invite_transfers',None):
                value['invite_transfer_sync']=self.invite_transfers.status
            transfer_packet=getattr(self.observed_source,'transfer',None) if self.source_only else None
            if transfer_packet:
                value['transfer_receipts']={key:transfer_packet.get(key) for key in ('enabled','ready','lost','last_sequence','acknowledged')}

            if self.growth_hud.latest:value['growth_hud']=self.growth_hud.latest
            if self.growth_feedback.latest:value['growth_feedback']=self.growth_feedback.latest
            if self.source_only:
                admitted=self.backend.semantic_admitted
                value.update(status='connected',execution_status='available' if admitted else 'unavailable',
                    execution_reason=None if admitted else 'native_host_not_admitted',
                    production_reason=(self.observed_source.production or {}).get('reason'),
                    kill_credit_source=('owned_native_trigger' if (self.observed_source.marker or {}).get('semantic_ready') and
                        not (self.observed_source.marker or {}).get('lost') else self.marker_ingress.reason or 'unavailable'))
                value['native_marker_semantic_ready']=bool((self.observed_source.marker or {}).get('semantic_ready'))
                growth=getattr(self.observed_source,'growth',None)
                value['native_growth_trigger']=dict({k:v for k,v in growth.items()if k!='records'},
                    event='growth.native_trigger',count_unit='native-state199-successor-dispatch',personal_kill_claim=False,
                    reason=self.native_growth_ingress.reason)if growth else None
                value['native_combo']=getattr(self.observed_source,'combo',None)
                value['native_backlash']=getattr(self.observed_source,'backlash',None)
                rune_proc=getattr(self.observed_source,'rune_proc',None)
                value['native_rune_proc']={k:v for k,v in rune_proc.items()if k!='records'}if rune_proc else None
                value['inventory_recovery']=self.inventory_checkpoint.latest
                general=getattr(self.observed_source,'general',None)
                if general:
                    value['general_effects']={**general,'execution_bound':snapshot['actor'].get('general_effects_verified') is True,
                        'verification':'owned row and configured filters; five attack node getters and HP/FP/stamina caches where applicable',
                        'condition_activation_verified':False,'final_combat_effect_verified':False,
                        'unavailable_sources':(['combo']if self.combo_ingress.reason or not(getattr(self.observed_source,'combo',None)or{}).get('ready')else[])+
                            (['nearby-ailment-backlash']if self.backlash_ingress.reason or not(getattr(self.observed_source,'backlash',None)or{}).get('ready')else[])+
                            (['flask']if not(getattr(self.observed_source,'flask',None)or{}).get('ready')else[])+
                            (['rune-balance']if type(snapshot.get('observation',{}).get('resources',{}).get('runes',{}).get('current'))is not int else[])+
                            (['rune-opportunity']if rune_proc and rune_proc.get('enabled') and (not rune_proc.get('ready') or self.rune_proc_ingress.reason)else[])+
                            (['native-growth-trigger']if growth and growth.get('enabled') and (not growth.get('ready') or self.native_growth_ingress.reason)else[])+
                            ([]if rune_proc and rune_proc.get('enabled')else['native-probability-result'])+
                            ['melee-shield-parry-success','rescue-and-team-authority','attributes-without-Nightembers']}
                ordinary=getattr(self.observed_source,'native_ordinary',None)
                if ordinary:
                    value['native_ordinary']={**ordinary,'execution_bound':snapshot['actor'].get('native_ordinary_verified') is True,
                        'verification':'original attachment rows, item passive/hit/condition cache and slot dispatch',
                        'condition_activation_verified':False,'shared_effect_id_conflict':'refuse before mutation; other sources retained'}
                plan=(getattr(self.native_run,'proof',{}) or {}).get('marker_credit_test')
                if plan:value['marker_credit_test']={**plan,'status':self.marker_ingress.reason,
                    'semantics':('same-scope continuous test candidates' if plan['version']==2 else 'bounded test candidate')+'; not universal native kill qualification'}
                if known_view is not None:
                    value['equipment_status']='partial' if known_view['unknown_slots'] else 'complete'
                    value['unknown_equipment_slots']=known_view['unknown_slots']
                    value['known_equipment_presence']=known_view['equipment_presence']
            value['runtime']={'connections':self.connection_count,'provider_epoch':packet['epoch'],'cursor':self.cursor,'last_result':self.last_result,'diagnostics':self.diagnostics[-8:]}
            if self.native_run and self.native_run.scope:
                value['session_semantics']=self.native_run.scope.get('semantics','expedition')
                if value['session_semantics']=='sandbox-test':
                    value['sandbox_test_scope']={key:self.native_run.scope[key] for key in ('confirmed_scene','boundary_sequence','actor_binding','map_evidence')}
            value['game_applied']=False if self.backend.origin=='replay' else any(a.get('origin')=='game' and a.get('status')=='applied' for a in (self.last_result or {}).get('acks',[]))
            return self.feed.publish(value)
        except SharedWaiting as exc:
            return self.feed.publish(dict(status='waiting',reason=str(exc),game_applied=False))
        except (OSError,Unavailable,Stale) as exc:
            if isinstance(exc,(OSError,Stale)):self.backend.disconnect();self.cursor_key=None
            return self._unknown('waiting',str(exc))
        except (KeyError,TypeError,ValueError,AttributeError) as exc:
            return self._unknown('blocked',str(exc))

    def _observed_equipment_events(self,now_ms,*,pending_only=False,catchup=True):
        r=self;run,player=r.backend.scope;ids=r.ingress.ids
        current={raw['held_hand']:raw['token'] for raw in r.backend.snapshot['items'] if raw.get('held_hand') and ids.item_id(run,raw['token'])}
        key='observed-held:'+run;row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
        saved=json.loads(row[0]) if row else {'revision':0,'hands':{}}
        known={raw['token'] for raw in r.backend.snapshot['items']}
        # Unknown lineage can hide an observation but cannot prove an unequip.
        # A still-current tracked item in a backup slot, or a different known
        # selected item, supplies the actual replacement evidence.
        for hand,token in saved['hands'].items():
            if hand not in current and token not in known:current[hand]=token
        # Event IDs and original event time survive a service crash midway.
        plan_key=key+':plan';row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(plan_key,)).fetchone()
        if not row and (pending_only or current==saved['hands']):return
        revision=saved['revision']+1
        plan=json.loads(row[0]) if row else {'revision':revision,'before':saved['hands'],'after':current,'time_ms':now_ms,'actor_epoch':r.backend.snapshot['actor']['epoch']}
        if not row:plan['item_revisions']={token:ids.item(ids.item_id(run,token))['revision'] for token in set(saved['hands'].values())|set(current.values())}
        if not row:r.store.db.execute('INSERT INTO meta VALUES(?,?)',(plan_key,canonical(plan)))
        for hand in ('right','left'):
            old=plan['before'].get(hand);new=plan['after'].get(hand)
            if old==new:continue
            for token,held in ((old,False),(new,True)):
                # A committed native drop already removed this hand. A later
                # replacement must not unequip a weapon now owned by a teammate.
                if token and not held and ids.item(ids.item_id(run,token)).get('owner')!=player:continue
                if token:r._event({'type':'weapon.equipped','item_token':token,'event_token':'observed-held:'+str(plan['revision'])+':'+hand+':'+str(held),
                    'actor_epoch':plan['actor_epoch'],'expected_item_revision':plan['item_revisions'][token],
                    'time_ms':plan['time_ms'],'payload':{'held':held,'hand':hand}})
        with r.store.transaction():
            r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,canonical({'revision':plan['revision'],'hands':plan['after']})))
            r.store.db.execute('DELETE FROM meta WHERE key=?',(plan_key,))
        if catchup and current!=plan['after']:r._observed_equipment_events(now_ms,catchup=False)

    def stop(self,timeout=2):
        self.stopped=True;cleanup='unavailable'
        try:
            if self.backend.client:
                status=self.backend.client.stop_runtime();deadline=time.monotonic()+timeout
                if status in (0,1):
                    cleanup='pending'
                    while time.monotonic()<deadline:
                        state=self.backend.client.runtime_packet(self.cursor)['state']
                        if state==3:cleanup='verified_owned_effects_removed';break
                        if state==4:cleanup='uncertain';break
                        time.sleep(.01)
        except (OSError,RuntimeError,ValueError):cleanup='uncertain'
        finally:self.backend.disconnect();self.ingress.ids.bindings.clear();self.ingress.held.clear()
        value=self._unknown('stopped','service_stopped');value['cleanup']=cleanup
        return self.feed.publish(value)


def main(argv=None,*,stop_event=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal',type=Path,required=True);parser.add_argument('--rules-db',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--mapping',type=Path);parser.add_argument('--attachments',type=Path)
    parser.add_argument('--profile',choices=('vanilla','arms-anew-moreweapons'),default='arms-anew-moreweapons',help='GameplayCore delivery profile, independent of account/run evidence')
    parser.add_argument('--port',type=int,default=18742);parser.add_argument('--interval',type=float,default=.25)
    parser.add_argument('--diagnose',action='store_true',help='validate assembly without finding or opening any game process')
    parser.add_argument('--mechanism-trace',type=Path,help='passive parry and grace changes on the existing connection')
    parser.add_argument('--team-identity-trace',type=Path,help='record local account/connection/run observations on the existing pipe; no team effects')
    parser.add_argument('--team-identity-peers',type=Path,help='Peer addresses and keys; authority selects the coordinator, shared_native_mainline explicitly enables experimental bloodthirst native execution')
    parser.add_argument('--sandbox-test-proof',type=Path,help='explicit actual Free Play entry and actor scope; not a normal expedition')
    args=parser.parse_args(argv)
    import os
    if os.environ.get('NIGHTEMBERS_EXPORT_DIAGNOSTICS')=='1':
        from .test_retention import export_diagnostics
        print(str(export_diagnostics(Path(__file__).resolve().parents[3])),flush=True)
        return
    if args.interval<.05:parser.error('interval must be at least .05 seconds')
    from .live_team_identity import LiveIdentity,load_config
    identity_config=load_config(args.team_identity_peers) if args.team_identity_peers else None
    codec=load_codec(args.mapping,args.attachments)
    if args.diagnose:
        print(canonical({'status':'assembly_available','backend':'NativePipeBackend','provider':'resident RPC13','game_applied':False,
                         'rewards_enabled':False,'reward_menu_entries':0,
                         'requires':['verified semantic provider','stable session/account/creation receipts','admitted actor and item journal keys','legacy suppression and attachment refresh']}));return
    sys.path.insert(0,str(ROOT/'gameplay-core'));from trial_rules import TrialRules as GameplayCore
    for path in (args.journal,args.rules_db):path.parent.mkdir(parents=True,exist_ok=True)
    from .test_retention import TestMaintenance
    maintenance=TestMaintenance(args.journal,args.rules_db,Path(__file__).resolve().parents[3]/'Logs')
    startup_maintenance=maintenance.run()
    store=Store(args.journal);rules=GameplayCore(args.rules_db);feed=TelemetryFeed(args.output)
    runtime=SoloRuntime(store,rules,codec,feed=feed,profile=args.profile,sandbox_test_proof=args.sandbox_test_proof);server=make_server(feed,args.port)
    import os
    if os.environ.get('NIGHTEMBERS_INVITE_RESCUE')=='1' and not identity_config:
        from .invite_rescue import InviteRescue
        # Only exchange rescue timers.
        runtime.invite_rescue=InviteRescue()
        # Growth stays personal even when rescue costs are shared.
    thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.1},daemon=True);thread.start()
    from .team_identity import IdentityTrace
    identity_trace=IdentityTrace(args.team_identity_trace) if args.team_identity_trace else None
    from .mechanism_trace import MechanismTrace
    if args.mechanism_trace is None and os.environ.get('NIGHTEMBERS_PARRY_TRACE')=='1':
        args.mechanism_trace=args.journal.parent/'parry-trace.jsonl'
    mechanism_trace=MechanismTrace(args.mechanism_trace) if args.mechanism_trace else None
    from .playtest_log import PlaytestLog
    log=PlaytestLog(Path(__file__).resolve().parents[3]/'Logs',args.journal.parent.name,rules.db)
    if startup_maintenance.get('pruned') or startup_maintenance.get('maintenance_error'):
        log.write(dict(kind='maintenance',**startup_maintenance))
    runtime.bridge.playtest_log=log
    live_identity=None
    try:
        if identity_config:live_identity=LiveIdentity(identity_config,profile=args.profile,store=store)
        while stop_event is None or not stop_event.is_set():
            started=time.monotonic()
            value=runtime.step()
            log.sample(value)
            cleaned=maintenance.after_step(value)
            if cleaned and (cleaned.get('pruned') or cleaned.get('maintenance_error')):
                log.write(dict(kind='maintenance',**cleaned))
            if identity_trace:identity_trace.poll(runtime)
            if mechanism_trace:mechanism_trace.poll(runtime,value)
            if live_identity:feed.publish(dict(value,team_identity=live_identity.poll(runtime)))
            deadline=max(started+args.interval,time.monotonic()+.05)
            while True:
                remaining=deadline-time.monotonic()
                if remaining<=0:break
                if value.get('status')!='connected' or runtime.growth_hud.last_selection is None:
                    time.sleep(remaining);break
                time.sleep(min(.05,remaining))
                if time.monotonic()>=deadline:break
                try:runtime.growth_hud.refresh_selection()
                except Exception as exc:
                    runtime.growth_hud.latest={'status':'unavailable','reason':str(exc)}
                    time.sleep(max(0,deadline-time.monotonic()));break
    except KeyboardInterrupt:pass
    finally:
        if live_identity:live_identity.close()
        if identity_trace:identity_trace.close()
        if mechanism_trace:mechanism_trace.close()
        runtime.stop();server.shutdown();server.server_close();thread.join(2);rules.close();store.close()


if __name__=='__main__':main()
