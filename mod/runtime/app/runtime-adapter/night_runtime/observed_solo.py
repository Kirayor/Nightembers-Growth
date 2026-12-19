"""Native receipt sources -> resident view and optional production binding.

C owns both fixed sample and complete attachment identity decoding. A supplies
the same current native item, loaded weapon row, complete attachments and
independent quality. Missing facts leave the event unconsumed.
"""
import json
import struct
import sys
from .backend import Unavailable,Stale
from .protocol import ROOT,Rejected


def weapon_fields(metadata):
    if metadata.get('status')!=1:raise Unavailable('native_loaded_weapon_row_unavailable')
    raw=bytes.fromhex(metadata['weapon_hex'])
    if len(raw)!=0x244:raise Rejected('native_loaded_weapon_row_size')
    # Current NR PARAMDEF DataVersion6; checked against serialized actual rows.
    out={name:struct.unpack_from('<H',raw,offset)[0] for name,offset in
         (('attackBasePhysics',0xc8),('attackBaseMagic',0xca),('attackBaseFire',0xcc),
          ('attackBaseThunder',0xce),('attackBaseDark',0x18c),('wepType',0x1a6))}
    out.update(enableMagic=raw[0x105]>>7&1,enableSorcery=raw[0x106]&1,enableMiracle=raw[0x106]>>1&1,
               swordArtsParamId=struct.unpack_from('<i',raw,0x198)[0])
    return out


class ObservedSoloSource:
    def __init__(self,runtime):
        self.r=runtime;self.packet=None;self.reason=None;self.entries=[]
        self.content=None;self.bindings=None;self.bundle=None;self.resolve_capabilities=None
        self.import_content=None;self.import_resources=None
        self.exclusions={}
        self.production=None
        self.general=None
        self.native_ordinary=None
        self.marker=None
        self.growth=None
        self.flask=None
        self.rune_proc=None
        self.transfer=None
        self.combo=None
        self.existing_equipment=None

    def _content(self):
        if self.content:return
        directory=ROOT/'content-delivery';sys.path.insert(0,str(directory))
        import resolve_test_supply,weapon_sources,attachment_resources
        path=directory/'test-supply-bindings.json'
        if not path.is_file():path=directory/'scratch/test-supply-bindings.json'
        self.bindings=json.loads(path.read_text(encoding='utf-8-sig'))
        path=directory/'attachment-resources.json'
        if not path.is_file():path=directory/'scratch/attachment-resources.json'
        self.bundle=attachment_resources.load_attachment_resources(path)
        self.content=resolve_test_supply.resolve_observed_sample
        self.resolve_capabilities=getattr(weapon_sources,'resolve_loaded_capabilities',None)
        self.controlled_attachments=set(self.bundle['attachment_ids'].values())
        self.controlled_attachments.update(value for binding in self.bindings['bindings'].values() for value in binding['attachment_ids'])

    def _import_content(self):
        if self.import_content:return
        try:
            for directory in ('gameplay-core','reinforcement-flow'):
                path=str(ROOT/directory)
                if path not in sys.path:sys.path.insert(0,path)
            from observed_affix import load_observed_affix_resources,resolve_observed_affix
            directory=ROOT/'content-delivery';bundle=directory/'attachment-resources.json'
            if not bundle.is_file():
                bundle=directory/'scratch/core-reinforcement-20261107/attachment-resources-staging.json'
            codec=getattr(getattr(self.r,'backend',None),'resolver',None)
            if any(key.startswith('attachment.ordinary.') for key in getattr(codec,'attachment_ids',{})):
                bundle=getattr(codec,'attachment_bundle_path',bundle)
            identity=getattr(codec,'identity_resources_path',None)
            if identity is None and (directory/'identity-resources.json').is_file():identity=directory/'identity-resources.json'
            config=ROOT/'release-candidate-config.json'
            expansion=json.loads(config.read_text(encoding='utf-8-sig'))['ordinaryNegativePolicy']['nativeExpansion']
            catalog=ROOT/('content-delivery/native-ordinary-catalog.json' if expansion['catalog']=='content-delivery/scratch/native-ordinary-20261108/native-ordinary-catalog.json' else expansion['catalog'])
            resources=load_observed_affix_resources(bundle,catalog,catalog.with_name('profile-readback.json'),config,identity)
        except (ImportError,OSError,ValueError,KeyError) as exc:
            raise Unavailable('native_observed_affix_resources_unavailable') from exc
        self.import_resources=resources
        self.import_content=resolve_observed_affix

    def _token(self,receipt,source):
        return 'creation:native:'+str(source['process_started'])+':'+str(source['epoch'])+':'+str(receipt['creation_id'])

    def _outside_reason(self,receipt,source,entry=None):
        # A saved domain item or a recognized custom ID is never downgraded
        # into an ordinary item just because one current fact is missing.
        if receipt.get('domain_key') or receipt.get('domain_uuid') or self.r.ingress.ids.item_id(self.r.ingress.run,self._token(receipt,source)):
            return None
        custom=entry['metadata']['custom_id'] if entry else None
        if custom is not None and str(custom) in self.bindings['bindings']:return None
        if any(value in self.controlled_attachments for value in receipt['attachments']):return None
        return 'outside_fixed_sample_attachment_namespace'

    def _actor_key(self,actor):
        r=self.r;key='observed-actor-key:'+r.ingress.run+':'+str(r.info['process_started'])+':'+str(actor['epoch'])
        with r.store.transaction():
            row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
            if row:return int(row[0])
            counter='observed-actor-key-counter';row=r.store.db.execute('SELECT body FROM meta WHERE key=?',(counter,)).fetchone()
            value=int(row[0])+1 if row else 1
            if value>=2**63:raise Rejected('observed_actor_key_capacity')
            r.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(counter,str(value)))
            r.store.db.execute('INSERT INTO meta VALUES(?,?)',(key,str(value)))
            return value

    def read(self, *, creation_history=True):
        r=self.r;client=r.backend.client;scope=r.native_run.scope
        if not scope:raise Unavailable('native_run_binding_unavailable')
        self._content()
        source=client.creation_sources();actor=client.actor_source();equipment=client.equipment_source()
        self.marker=client.marker_packet() if hasattr(client,'marker_packet') else None
        self.growth=client.growth_packet() if hasattr(client,'growth_packet') else None
        self.flask=client.flask_packet() if hasattr(client,'flask_packet') else None
        self.rune_proc=client.rune_proc_packet() if hasattr(client,'rune_proc_packet') else None
        self.transfer=client.transfer_packet() if hasattr(client,'transfer_packet') else None
        self.combo=client.combo_status() if hasattr(client,'combo_status') else None
        self.backlash=client.backlash_status() if hasattr(client,'backlash_status') else None
        self.existing_equipment=client.existing_equipment() if hasattr(client,'existing_equipment') else None
        now=source['read_ms']
        if (not source['profile_valid'] or not source['phase_current'] or not 0<=now-source['uptime_ms']<2500 or
            source['process_started']!=r.info['process_started'] or not source['account_status'] or
            scope['account']!='account:steam:'+str(source['steam_id'])):
            facts = {
                'profile': bool(source['profile_valid']), 'phase': bool(source['phase_current']),
                'process': source['process_started'] == r.info['process_started'],
                'account': bool(source['account_status']),
                'account_match': scope['account'] == 'account:steam:' + str(source['steam_id']),
                'fresh': 0 <= now - source['uptime_ms'] < 2500,
                'actor': bool(actor['status']), 'equipment': bool(equipment['status']),
            }
            missing = ','.join(k for k, value in facts.items() if not value)
            raise Unavailable('native_observed_account_phase_unavailable:' + missing +
                              ':growth_sequence=' + str((self.growth or {}).get('last_sequence')) +
                              ':item_sequence=' + str(source['last_sequence']))
        # These RPCs may straddle a real phase. A newer equipment sample is
        # not stale merely because the source header was read one RPC earlier.
        now=max(now,actor['read_ms'],equipment['read_ms'],client.uptime_ms())
        if (not actor['status'] or actor['actor']!=source['actor'] or not equipment['status'] or
            (equipment['actor'],equipment['actor_epoch'])!=(actor['actor'],actor['epoch']) or not 0<=now-equipment['read_ms']<2500):
            raise Unavailable('native_observed_actor_equipment_unavailable')
        checkpoint=getattr(r,'inventory_checkpoint',None)
        if checkpoint:checkpoint.observe(source,actor,self)
        cursor=0;entries=[];pending_items={}
        for _ in range(512):
            page=client.current_items(cursor)
            if (page['process_started'],page['epoch'])!=(source['process_started'],source['epoch']):raise Stale('native_observed_items_source_changed')
            for entry in page['items']:
                rec=entry['receipt']
                current=rec['state']==1 and rec['actor']==actor['actor'] and 0<=page['read_ms']-rec['checked_ms']<2500
                managed=self._outside_reason(rec,source,entry) is None
                if managed and rec['state']==1 and rec['actor']==actor['actor'] and (not current or not entry['quality']['status'] or not entry['metadata']['status']):
                    pending_items[rec['creation_id']]=rec['handle']
                    continue
                if current:
                    entries.append(entry)
            if page['done']:break
            cursor=page['next_index']
        else:raise Unavailable('native_current_items_page_limit')
        now=max(now,page['read_ms'])
        if not 0<=now-min(source['uptime_ms'],equipment['read_ms'])<2500:raise Unavailable('native_observed_phase_expired')
        if len({e['receipt']['creation_id'] for e in entries})!=len(entries):raise Stale('native_observed_items_changed_during_read')
        self.entries=entries;self.pending_items=pending_items;self.reason=None
        scene='observed-binding:'+str(source['process_started'])+':'+str(actor['epoch'])
        snapshot={'verified_events':['session.start','session.end','weapon.acquired','weapon.upgraded','weapon.equipped','resource.changed','tick'],
                  'session':{},'scene':scene,'actor':{'key':self._actor_key(actor),'epoch':actor['epoch'],
                  'binding_epoch':self._actor_key(actor),'team_actor_slot':0},'items':[],
                  'run_ms':r.native_run.clock(now),'observation':{},
                  'state_receipt':'observed-equipment:'+str(source['process_started'])+':'+str(source['epoch'])+':'+str(now)}
        if equipment['hp_status']:snapshot['observation']['resources']={'hp':{'current':equipment['hp'],'maximum':equipment['max_hp']}}
        snapshot['creation_source']={'epoch':source['epoch'],'process_started':source['process_started'],
                                    'actor_address':actor['actor'],'scene':scene,'facts':[]}
        if creation_history:
            snapshot['creation_source']['facts']=self._facts(source)
        # A nullable observation also reports unavailable current source state;
        # it never promotes a missing/wrong-scope packet to a native stage.
        snapshot['verified_events'].append('combo.changed')
        snapshot['verified_events'].append('backlash.observed')
        if self.marker and self.marker.get('enabled') and self.marker.get('listener_ready') and self.marker.get('semantic_ready') and not self.marker.get('lost'):
            snapshot['verified_events'].append('enemy.defeated')
        if self.flask and self.flask.get('enabled') and self.flask.get('ready') and not self.flask.get('lost'):
            snapshot['verified_events'].append('flask.used')
            frame=self.flask['current']
            if (self.flask['process_started'],self.flask['actor_key'],self.flask['actor_epoch'])==(source['process_started'],snapshot['actor']['key'],actor['epoch']) and 0<=self.flask['read_ms']-frame['uptime_ms']<2500:
                snapshot['observation']['ailments']=frame['ailments']
        if self.growth and self.growth.get('enabled') and self.growth.get('ready') and not self.growth.get('lost'):
            snapshot['verified_events'].append('growth.native_trigger')
        if self.rune_proc and self.rune_proc.get('enabled') and self.rune_proc.get('ready') and not self.rune_proc.get('lost'):
            snapshot['verified_events'].append('attack.rune_opportunity')
        if self.transfer and self.transfer.get('enabled') and self.transfer.get('ready') and not self.transfer.get('lost'):
            if (self.transfer['process_started'],self.transfer['actor_key'],self.transfer['actor_epoch'])==(source['process_started'],snapshot['actor']['key'],actor['epoch']):
                snapshot['verified_events'].append('weapon.dropped')
        self.production=None
        self.general=None
        self.native_ordinary=None
        self.equipment=equipment;self.refresh_bindings(snapshot)
        if hasattr(client,'production_status'):
            production=client.production_status()
            if production['enabled']:
                from .paused_sources import archive_previous_binding
                archive_previous_binding(r,{'marker':self.marker,'growth':self.growth,'flask':self.flask,'transfer':self.transfer,'rune_proc':self.rune_proc},actor)
                agreed=client.production_agree(process_started=source['process_started'],actor_epoch=actor['epoch'],
                    actor_key=snapshot['actor']['key'],steam_id=source['steam_id'])
                if agreed not in (0,1):raise Unavailable('native_production_journal_refused:'+str(agreed))
                production=client.production_status();self.production=production;now=max(now,production['read_ms'])
                if self.execution_bound(snapshot,now=now):
                    snapshot['actor'].update(production_candidate=True,native_source=production['native_source'],
                        legacy_output_suppressed=True,isolated_effects=True,attachment_identity_only=True,legacy_listeners_suppressed=True)
                    snapshot['active_effects']=production['active_effects']
                    if hasattr(client,'native_ordinary_status'):
                        self.native_ordinary=client.native_ordinary_status()
                        if self.native_ordinary.get('enabled') and self.native_ordinary.get('bound'):
                            snapshot['actor']['native_ordinary_verified']=True
                    if hasattr(client,'general_effect_status'):
                        self.general=client.general_effect_status()
                        if self.general.get('enabled') and self.general.get('bound'):
                            snapshot['actor']['general_effects_verified']=True
                            properties=client.properties(snapshot['actor']['key'])
                            if (properties.get('actor'),properties.get('epoch'))==(snapshot['actor']['key'],actor['epoch']) and properties.get('stale') is False:
                                snapshot['properties']=properties
                                from .properties import value
                                values=properties['values']
                                for name,index in (('hp',0),('fp',2),('stamina',4),('runes',6)):
                                    if name=='runes':
                                        snapshot['observation'].setdefault('resources',{})[name]={'current':value(values[index]),'maximum':None};continue
                                    current,maximum=value(values[index]),value(values[index+1])
                                    if type(current) is int and type(maximum) is int and maximum>0 and -100<=current<=maximum:
                                        snapshot['observation'].setdefault('resources',{})[name]={'current':current,'maximum':maximum}
                    self.refresh_bindings(snapshot)
        self.packet={'state':1,'proofs':0,'origin':1,'epoch':source['epoch'],'uptime_ms':now,'snapshot_at_ms':min(source['uptime_ms'],equipment['read_ms']),
                     'snapshot':snapshot,'events':[],'first_sequence':1,'last_sequence':0,'overwritten':0}
        return self.packet

    def execution_bound(self,snapshot,*,now=None):
        """Only the typed process-local driver status can enable execution."""
        status=self.production;actor=snapshot['actor'];r=self.r
        if not status or not status['enabled'] or not status['ready'] or status['reason']!=10 or status['proof_flags']!=63 or status['effects_status']!=1:return False
        now=self.packet['uptime_ms'] if now is None and self.packet else now
        return (type(now) is int and -250<=now-status['read_ms']<2500 and
            (status['process_started'],status['actor_key'],status['actor_epoch'],status['steam_id'])==
            (r.info['process_started'],actor['key'],actor['epoch'],int(r.native_run.scope['account'].split(':')[-1])))

    def refresh_bindings(self,snapshot):
        r=self.r;ids=r.ingress.ids;items=[]
        for entry in self.entries:
            rec=entry['receipt'];token='creation:native:'+str(r.info['process_started'])+':'+str(snapshot['creation_source']['epoch'])+':'+str(rec['creation_id'])
            item=ids.item_id(r.ingress.run,token);state=ids.item(item) if item else {}
            raw={'token':token,'handle':rec['handle'],'address':rec['address'],'definition':rec['definition'],
                 'attach_slots':rec['attachments'],'item_revision':state.get('revision',0),'item_key':rec['domain_key'] if rec['mapped'] else 0}
            if self.production:
                native=next((value for value in self.production['items'] if value['key']==raw['item_key']),None)
                raw['identity_cache_verified']=bool(native and native['identity_cache'] and
                    (native['revision'],native['native_version'],native['handle'],native['definition'],native['attachments'])==
                    (raw['item_revision'],rec['native_version'],raw['handle'],raw['definition'],raw['attach_slots']) and
                    0<=self.production['read_ms']-native['checked_ms']<2500)
            # This NR controller groups slots 0..2 as left and 3..5 as right.
            # Saved 05 records show the user's left-hand switch in group 0.
            # Hand labels describe selection only, never effect eligibility.
            hands=[hand for index,hand in enumerate(('left','right')) if self.equipment['selected'][index]==rec['handle']]
            if len(hands)==1:raw['held_hand']=hands[0]
            items.append(raw)
        snapshot['items']=items
        # Selection controls the read-only detail view. All current owned
        # items above, including backups, remain available for identity and
        # attachment binding. Prefer the sole known selected item; otherwise
        # retain controller group order (left first for this profile).
        known={raw['handle'] for raw in items if ids.item_id(r.ingress.run,raw['token'])}
        selected=[v for v in self.equipment['selected'] if v in known]
        snapshot['selected_handle']=selected[0] if len(selected)==1 else self.equipment['selected'][0]

    def equipment_snapshot(self,snapshot):
        """Map the six native slots to B's single resource.changed interface."""
        r=self.r;run,player=r.backend.scope;ids=r.ingress.ids
        handles=self.equipment['handles'];selected=self.equipment['selected_slots']
        if len(handles)!=6 or len(selected)!=2 or not 0<=selected[0]<3 or not 3<=selected[1]<6:
            raise Unavailable('native_equipment_slot_layout_unavailable')
        raw_by_handle={raw['handle']:raw for raw in snapshot['items']}
        slots=[];evidence=[]
        entries={entry['receipt']['handle']:entry for entry in self.entries}
        for index,handle in enumerate(handles):
            if handle==0xffffffff:
                slots.append(None);evidence.append({'slot':index,'handle':handle,'classification':'empty'});continue
            raw=raw_by_handle.get(handle);item=ids.item_id(run,raw['token']) if raw else None
            if item is not None:
                state=ids.item(item)
                if (state.get('owner')!=player or state.get('revision')!=raw['item_revision'] or state.get('definition')!=raw['definition']):
                    slots.append(None)
                    evidence.append({'slot':index,'handle':handle,'classification':'pending','reason':'binding_changed'})
                    continue
                slots.append(item);evidence.append({'slot':index,'handle':handle,'classification':'managed','item':item});continue
            if handle in getattr(self,'pending_items',{}).values():
                slots.append(None);evidence.append({'slot':index,'handle':handle,'classification':'pending','reason':'current_item_readback_pending'})
                continue
            entry=entries.get(handle);rec=entry['receipt'] if entry else {};metadata=entry.get('metadata',{}) if entry else {}
            existing=self.existing_equipment
            if entry is None and existing and existing.get('valid'):
                frame=existing['equipment'];native=existing['items'][index]
                if ((existing['process_started'],existing['steam_id'],frame['actor'],frame['actor_epoch'])==
                    (r.info['process_started'],int(r.native_run.scope['account'].split(':')[-1]),self.equipment['actor'],snapshot['actor']['epoch']) and
                    frame['handles']==handles and frame['selected_slots']==selected and
                    0<=existing['read_ms']-frame['read_ms']<2500 and native['metadata'].get('status')==1):
                    rec=dict(native['receipt'],actor=frame['actor']);metadata=native['metadata'];entry={'receipt':rec,'metadata':metadata}
                    raw={'handle':handle,'definition':rec['definition']}
            marker=self.marker
            if entry is None and marker and marker.get('enabled') and marker.get('current_valid'):
                frame=marker['current_equipment']
                if ((marker['process_started'],marker['actor_key'],marker['actor_epoch'])==
                    (r.info['process_started'],snapshot['actor']['key'],snapshot['actor']['epoch']) and
                    frame['handles']==handles and frame['selected_slots']==selected and
                    0<=marker['read_ms']-frame['read_ms']<2500):
                    native=marker['current_items'][index]
                    if native['handle']==handle:
                        rec=dict(native);metadata={'custom_id':native['custom_id']};entry={'receipt':rec,'metadata':metadata}
                        raw={'handle':handle,'definition':rec['definition']}
            frame=getattr(self,'inventory_frame',None)
            if entry is None and frame and frame[:2]==(self.equipment['actor'],snapshot['actor']['epoch']) and abs(frame[2]-self.equipment['read_ms'])<2500:
                inventory=self.inventory_items.get(handle)
                if inventory:
                    rec=inventory
                    metadata={'custom_id':rec['custom_id']}
                    entry={'receipt':rec,'metadata':metadata}
                    raw={'handle':handle,'definition':rec['definition']}
            attachments=rec.get('attachments')
            complete=(raw is not None and isinstance(attachments,list) and len(attachments)==3 and
                      all(type(value) is int for value in attachments) and type(metadata.get('custom_id')) is int)
            reason=self._outside_reason(rec,snapshot['creation_source'],entry) if complete else None
            if not reason:
                # Keep the failed item visible in the shareable playtest log;
                # final inventory alone cannot explain an earlier dropped item.
                diagnostic=dict(reason='native_equipment_slot_identity_unavailable',slot=index)
                if complete:
                    diagnostic.update(definition=rec['definition'],custom_id=metadata['custom_id'],
                                      attachments=list(attachments))
                if getattr(r,'diagnostics',None) is not None:r.diagnostics.append(diagnostic)
                slots.append(None)
                evidence.append(dict(diagnostic,handle=handle,classification='pending'))
                continue
            slots.append(None);evidence.append({'slot':index,'handle':handle,'classification':'unmanaged',
                'reason':reason,'creation_id':rec['creation_id'],'definition':rec['definition'],
                'custom_id':metadata['custom_id'],'attachments':list(attachments)})
        duplicates={item for item in slots if item is not None and slots.count(item)>1}
        for index,item in enumerate(slots):
            if item in duplicates:
                slots[index]=None
                evidence[index]={'slot':index,'handle':handles[index],'classification':'pending','reason':'duplicate_item'}
        for index,slot in enumerate(selected):
            if self.equipment['selected'][index]!=handles[slot]:raise Stale('native_equipment_selected_slot_changed')
        self.equipment_evidence={'actor_epoch':snapshot['actor']['epoch'],'slots':evidence,
            'selected_slots':list(selected),'selected':list(self.equipment['selected'])}
        return {'equipment_slots':slots,'held_slots':{'left':slots[selected[0]],'right':slots[selected[1]]}}

    def _facts(self,source):
        self._content();r=self.r;client=r.backend.client;entries={e['receipt']['creation_id']:e for e in self.entries};facts=[];self.exclusions={}
        key='creation-cursor:'+r.ingress.run+':'+str(source['process_started'])+':'+str(source['epoch'])
        saved=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone();cursor=int(saved[0]) if saved else 0
        for _ in range(32):
            page=client.creation_receipts(cursor);quality=client.creation_sources(cursor)
            if any((v['process_started'],v['epoch'])!=(source['process_started'],source['epoch']) for v in (page,quality)):raise Stale('native_observed_history_source_changed')
            qmap={v['sequence']:v for v in quality['records']}
            for rec in page['records']:
                cursor=rec['sequence'];entry=entries.get(rec['creation_id']);q=qmap.get(cursor)
                fact={key:rec[key] for key in ('sequence','creation_id','native_version','definition','before_definition')}
                consumer=getattr(r,'creation_ingress',None)
                if consumer is not None and consumer.completed(rec,page):
                    facts.append(dict(fact,disposition='completed'));continue
                if entry is None and rec['creation_id'] in getattr(self,'pending_items',{}):
                    facts.append(dict(fact,disposition='pending',reason='native_current_item_readback_pending'))
                    continue
                if entry is None and consumer is not None and consumer.retired_unadmitted(rec,page):
                    fact.update(disposition='retired_unadmitted',reason='native_incarnation_changed_before_domain_admission',
                                attachments=rec['attachments'],native_state=rec['state'],native_reason=rec['reason'])
                    self.exclusions[cursor]=fact;facts.append(fact);continue
                reason=self._outside_reason(rec,source,entry)
                if reason:
                    fact.update(disposition='outside_fixed_samples',reason=reason,attachments=rec['attachments'],
                                observed_custom_id=entry['metadata']['custom_id'] if entry else None)
                    self.exclusions[cursor]=fact;facts.append(fact);continue
                try:
                    token='creation:native:'+':'.join(map(str,(source['process_started'],source['epoch'],rec['creation_id'])))
                    if r.store.db.execute('SELECT 1 FROM meta WHERE key=?',('transfer-pending:'+r.ingress.run+':'+token,)).fetchone():
                        raise Unavailable('transfer_item_identity_pending')
                    saved=consumer.saved_fact(rec,page) if consumer is not None else None
                    if saved is not None:
                        if rec['kind']==1:
                            self._import_content();self._project_loaded_proof(rec)
                        fact.update(payload=saved['payload'],time_ms=saved['time_ms'])
                    else:
                        from .transfers import payload_for
                        transferred=payload_for(self,rec,entry,q,source)
                        shared=getattr(r,'shared_loop',None)
                        if shared:
                            from .shared_transfers import pickup_payload
                            shared_payload=pickup_payload(shared,self,rec,entry,q,source)
                            if shared_payload is not None:transferred=shared_payload
                        fact['payload']=transferred if transferred is not None else self._payload(rec,entry,q)
                        if rec['kind']==1 and fact['payload'].get('affix') and entry:
                            override=entry['override_skill']
                            skill=override if override>=0 else weapon_fields(entry['metadata'])['swordArtsParamId']
                            fact['payload']['native_loadout']={'skill':skill,'spells':entry['spells']}
                            prior_item=r.ingress.ids.item_id(r.ingress.run,token)
                            state=getattr(r.rules,'state',None) or {}
                            prior=state.get('weapons',{}).get(prior_item)
                            if prior and prior.get('capabilities') is not None:
                                fact['payload']['capabilities']=prior['capabilities']
                            else:
                                fact['payload']['capabilities']=dict(fact['payload']['capabilities'],weapon_skill_id=skill)
                except Unavailable as exc:
                    fact.update(disposition='pending',reason=str(exc))
                    if self.reason is None:self.reason=str(exc)
                facts.append(fact)
            if cursor>=page['last_sequence'] or not page['records']:return facts
        raise Unavailable('native_observed_history_page_limit')

    def _project_loaded_proof(self,receipt):
        project={value['attachment_id']:bytes.fromhex(value['attachment']['row_hex'])
            for value in self.import_resources['native'].project_entries.values()}
        for attachment in receipt['attachments']:
            if attachment not in project:continue
            client=getattr(getattr(self.r,'backend',None),'client',None)
            reader=getattr(client,'native_ordinary_loaded_row',None)
            if reader is None:raise Unavailable('native_project_attachment_loaded_proof_missing')
            if reader(attachment)!=project[attachment]:raise Unavailable('native_project_attachment_loaded_row_mismatch')

    def _payload(self,rec,entry,q):
        if not entry or not q:raise Unavailable('native_managed_creation_facts_pending')
        current=entry['receipt'];metadata=entry['metadata']
        if current['attachments']!=rec['attachments'] or metadata['base_definition']!=rec['definition']//100*100:raise Stale('native_observed_item_metadata_changed')
        if not entry['quality']['status'] or not metadata['status']:raise Unavailable('native_managed_loaded_metadata_pending')
        payload={'definition':rec['definition']}
        if rec['kind']==1:
            if not q['after']['status']:raise Unavailable('native_loaded_custom_quality_unavailable')
            observed={'origin':'game','stable_item':'creation-source:'+str(rec['creation_id']),
                'same_item_verified':True,'attachments_complete_verified':True,'quality_verified':True,
                'observed_custom_id':metadata['custom_id'],'observed_attachment_ids':rec['attachments'],
                'observed_quality':q['after']['rarity'],'observed_base_weapon_definition':metadata['base_definition'],'base_definition_verified':True}
            if str(metadata['custom_id']) in self.bindings['bindings']:
                # Registered test IDs retain their exact row/attachment checks;
                # a broken sample must never fall through to a different import.
                if not metadata['custom_status']:raise Unavailable('native_loaded_custom_quality_unavailable')
                custom=bytes.fromhex(metadata['custom_hex'])
                if struct.unpack_from('<i',custom,4)[0]!=metadata['base_definition']:raise Unavailable('native_loaded_custom_target_mismatch')
                observed['custom_id_verified']=True
                match=self.content(self.bindings,observed,self.bundle)
                reason='native_fixed_sample_'
            else:
                loaded_target=None
                if metadata['custom_status']:
                    loaded_target=struct.unpack_from('<i',bytes.fromhex(metadata['custom_hex']),4)[0]
                self._import_content()
                self._project_loaded_proof(rec)
                # Current inventory slots do not establish the separate native
                # ordinary ownership proof required by C's original-ID decoder.
                observed.update(weapon_fields_verified=True,observed_weapon_fields=weapon_fields(metadata),
                    native_ordinary_owned_verified=False)
                from reward_identity import generated_attachments
                try:
                    generated=generated_attachments(metadata['custom_id'],metadata['base_definition'],rec['attachments'],loaded_target=loaded_target)
                except ValueError as exc:
                    raise Unavailable(str(exc)) from exc
                if generated is not None:
                    observed['observed_attachment_ids']=generated
                match=self.import_content(observed,self.import_resources)
                reason='native_observed_affix_'
            if match['status']!='matched_uncommitted':raise Unavailable(reason+match['reason'])
            if not self.resolve_capabilities:raise Unavailable('native_loaded_capability_resolver_unavailable')
            caps=self.resolve_capabilities(weapon_fields(metadata))
            if not isinstance(caps,dict) or not isinstance(caps.get('capabilities'),list) or not isinstance(caps.get('actions'),dict):raise Unavailable('native_loaded_capability_resolver_contract')
            payload.update(affix=match['affix'],affix_quality=match['affix_quality'],capabilities=caps)
        return payload

def loaded_capabilities(source,rec,entry,packet):
    fields=weapon_fields(entry['metadata'])
    # The native instance may override the weapon row (ordinary custom arts).
    # Both the query and the loaded fallback belong to this exact incarnation.
    override=source.r.backend.client.creation_skill(process_started=packet['process_started'],epoch=packet['epoch'],
        creation_id=rec['creation_id'],native_version=rec['native_version'],handle=rec['handle'],definition=rec['definition'])
    if override>=0:fields['swordArtsParamId']=override
    return source.resolve_capabilities(fields)

