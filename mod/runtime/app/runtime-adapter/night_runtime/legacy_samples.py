"""Narrow C-data alias for an actual legacy fixed-sample acquisition in tests."""
import copy
import json

from .backend import Unavailable,Stale
from .observed_solo import ObservedSoloSource,weapon_fields
from .protocol import Rejected,canonical


class LegacyObservedSoloSource(ObservedSoloSource):
    def __init__(self,runtime):
        super().__init__(runtime);self.legacy_matches={};self.legacy_content=None

    def _content(self):
        super()._content()
        import resolve_test_supply
        self.legacy_content=getattr(resolve_test_supply,'resolve_observed_legacy_sample',None)
        # Legacy controlled tags are unknown managed items until recognized;
        # absence of a modern custom ID cannot make them ordinary equipment.
        self.controlled_attachments.update(self.bundle.get('legacy_attachment_ids',[]))

    def known_equipment_snapshot(self,snapshot):
        from .known_equipment import observe
        return observe(self,snapshot)

    def partial_equipment_execution_verified(self,snapshot,binding):
        r=self.r
        if (not r.native_run.scope or
            getattr(r.rules,'EQUIPMENT_PRESENCE_VERSION',0)!=1):return False
        view=self.known_equipment_snapshot(snapshot);run,player=r.backend.scope
        owned={item for item,w in r.rules.state['weapons'].items() if w['owner']==player}
        known=set(view['known_bindings'])
        if not known or not known<=owned or not all(view['held_known'].values()):return False
        basis=r.rules.state['players'].get(player,{})
        if ({item:(basis.get('equipment_presence') or {}).get(item) for item in known}!=view['equipment_presence'] or
            {hand:basis.get('slots',{}).get(hand) for hand in ('left','right')}!=view['held_slots']):return False
        # Unresolved saved weapons keep their ledger, but cannot contribute to
        # an aggregate emitted on behalf of independently verified new items.
        if any(present is True and item not in known for item,present in (basis.get('equipment_presence') or {}).items()):return False
        if set(r.rules._sources(player))-known:return False
        if any(not binding['items'].get(item,{}).get('identity_cache_verified') for item in known):return False
        row=r.store.db.execute('SELECT body FROM meta WHERE key=?',('known-equipment-basis:'+run,)).fetchone()
        return bool(row and json.loads(row[0])==view)

    def _payload(self,rec,entry,q):
        r=self.r;scope=r.native_run.scope
        if rec['kind']!=1 or not scope or scope.get('semantics')!='sandbox-test' or self.legacy_content is None:
            return super()._payload(rec,entry,q)
        if not entry or not q:raise Unavailable('legacy_fixed_alias_current_facts_pending')
        current=entry['receipt'];m=entry['metadata'];quality=q['after']
        if (current['attachments']!=rec['attachments'] or current['creation_id']!=rec['creation_id'] or
            current['native_version']!=rec['native_version'] or not entry['quality']['status'] or not m['status'] or
            not quality['status'] or entry['quality']['rarity']!=quality['rarity']):
            raise Unavailable('legacy_fixed_alias_facts_mismatch')
        observed={'origin':'game','stable_item':'creation:native:'+str(r.info['process_started'])+':'+str(scope['epoch'])+':'+str(rec['creation_id']),
            'same_item_verified':True,'attachments_complete_verified':True,'quality_verified':True,
            'observed_custom_id':m['custom_id'],'custom_id_verified':bool(m['custom_status']),
            'observed_attachment_ids':list(rec['attachments']),'observed_quality':quality['rarity'],
            'observed_base_weapon_definition':m['base_definition'],'base_definition_verified':True,
            'observed_weapon_definition':rec['definition']}
        match=self.legacy_content(observed,self.bundle)
        if match.get('status')!='matched_uncommitted':return super()._payload(rec,entry,q)
        caps=self.resolve_capabilities(weapon_fields(m))
        if not isinstance(caps,dict) or not isinstance(caps.get('capabilities'),list) or not isinstance(caps.get('actions'),dict):
            raise Unavailable('native_loaded_capability_resolver_contract')
        self.legacy_matches[rec['sequence']]={'creation_id':rec['creation_id'],'native_version':rec['native_version'],
            'attachments':list(rec['attachments']),'definition':rec['definition'],'content_match':copy.deepcopy(match)}
        return {'definition':rec['definition'],'affix':copy.deepcopy(match['affix']),
            'affix_quality':match['affix_quality'],'capabilities':caps}

    def read(self, *, creation_history=True):
        self.legacy_matches={}
        packet=super().read(creation_history=creation_history)
        if not creation_history:return packet
        r=self.r;scope=r.native_run.scope
        if self.marker and not self.marker.get('semantic_ready'):
            from .sandbox_marker_test import admission
            try:plan=admission(r,self.marker)
            except Unavailable:plan=None
            if plan:packet['snapshot']['verified_events'].append('enemy.defeated')
        if not scope or scope.get('semantics')!='sandbox-test' or r.store.db.in_transaction:return packet
        source=packet['snapshot']['creation_source']
        prefix=r.ingress.run+':'+str(source['process_started'])+':'+str(source['epoch'])
        cursor_key='creation-cursor:'+prefix
        # An earlier version may have consumed this very event as an outside
        # sample. Re-read its actual retained RPC17/19 record, not a JSON event.
        cursor=r.store.db.execute('SELECT body FROM meta WHERE key=?',(cursor_key,)).fetchone()
        sequence=int(cursor[0]) if cursor else 0
        old=r.store.db.execute('SELECT body FROM meta WHERE key=?',('creation-excluded:'+prefix+':'+str(sequence),)).fetchone()
        old_decision=json.loads(old[0]) if old else None
        old_token=('creation:native:'+str(source['process_started'])+':'+str(source['epoch'])+':'+str(old_decision['creation_id'])) if old_decision else None
        if sequence>0 and old and self.legacy_content is not None and not r.ingress.ids.item_id(r.ingress.run,old_token):
            births=r.backend.client.creation_receipts(sequence-1);qualities=r.backend.client.creation_sources(sequence-1)
            if ((births['process_started'],births['epoch'])!=(source['process_started'],source['epoch']) or
                (qualities['process_started'],qualities['epoch'])!=(source['process_started'],source['epoch'])):
                raise Stale('legacy_fixed_actual_source_changed')
            if (not births['source_active'] or births['capacity_lost'] or not qualities['profile_valid'] or
                not qualities['phase_current'] or not qualities['account_status'] or
                qualities['steam_id']!=int(scope['account'].split(':')[-1]) or qualities['actor']!=self.equipment['actor']):
                raise Unavailable('legacy_fixed_actual_authority_unavailable')
            rec=next((v for v in births['records'] if v['sequence']==sequence),None)
            q=next((v for v in qualities['records'] if v['sequence']==sequence),None)
            entry=next((v for v in self.entries if rec and v['receipt']['creation_id']==rec['creation_id']),None)
            if (rec and rec['kind']==1 and rec['state']==1 and not rec['reason'] and
                0<=births['uptime_ms']-rec['checked_ms']<2500 and rec['occurred_ms']>=scope['creation_start_ms']):
                try:payload=self._payload(rec,entry,q)
                except Unavailable:payload=None
                if payload is not None and sequence in self.legacy_matches:
                    facts=packet['snapshot']['creation_source']['facts']
                    if not any(v['sequence']==sequence for v in facts):
                        facts.append({key:rec[key] for key in ('sequence','creation_id','native_version','definition','before_definition')}|{'payload':payload})
                        facts.sort(key=lambda v:v['sequence'])
        for sequence,match in self.legacy_matches.items():
            exclusion_key='creation-excluded:'+prefix+':'+str(sequence)
            old=r.store.db.execute('SELECT body FROM meta WHERE key=?',(exclusion_key,)).fetchone()
            cursor=r.store.db.execute('SELECT body FROM meta WHERE key=?',(cursor_key,)).fetchone()
            token='creation:native:'+str(source['process_started'])+':'+str(source['epoch'])+':'+str(match['creation_id'])
            if not old or not cursor or int(cursor[0])!=sequence or r.ingress.ids.item_id(r.ingress.run,token):continue
            decision=json.loads(old[0])
            if (decision.get('disposition')!='outside_fixed_samples' or decision.get('reason')!='outside_fixed_sample_attachment_namespace' or
                any(decision.get(key)!=match[key] for key in ('creation_id','native_version','attachments','definition'))):
                raise Stale('legacy_fixed_exclusion_correction_mismatch')
            correction='legacy-fixed-exclusion-correction:'+prefix+':'+str(sequence)
            with r.store.transaction():
                r.store.db.execute('INSERT OR IGNORE INTO meta VALUES(?,?)',(correction,canonical({'prior_exclusion':decision,'actual_current_match':match})))
                r.store.db.execute('UPDATE meta SET body=? WHERE key=? AND body=?',(str(sequence-1),cursor_key,cursor[0]))
            # Original exclusion remains as history; actual RPC17 receipt is
            # reconsumed by the usual creation ingress, UUID and dedup rules.
            self.exclusions.pop(sequence,None)
        return packet
