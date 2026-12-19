"""Normalize verified lifecycle/outcome receipts, never raw memory guesses.

A verified creation receipt can originate a journaled managed UUID. Later
acquisition/transfer requires that lineage; session/account identities and
native success/source semantics remain unavailable until their hooks are proven.
"""
import json
from .identity import Identities
from .protocol import Rejected


class HookIngress:
    def __init__(self, identities, contract, *, origin="replay", verified_hooks=(),shield_classifier=None):
        if not isinstance(identities, Identities):
            raise TypeError("identities required")
        self.ids, self.contract = identities, contract
        self.origin, self.verified_hooks = origin, frozenset(verified_hooks)
        self.run = self.team = None
        self.players = {}
        self.held = {}
        self.shield_classifier=shield_classifier

    def start(self, session_token, party_token, accounts, *, evidence, domain_run_id=None):
        if self.origin == "game" and evidence != "verified_hook":
            raise Rejected("session_hook_unverified")
        previous=self.run
        self.run = self.ids.stable("run", "", session_token, evidence=evidence, domain_id=domain_run_id)
        self.team = self.ids.stable("team", self.run, party_token, evidence=evidence)
        self.players = {account: self.ids.stable("player", self.run, account, evidence=evidence) for account in accounts}
        if self.run!=previous:self.held.clear();self.ids.bindings.clear()
        return {"run": self.run, "team": self.team, "players": dict(self.players)}

    def event(self, kind, account, payload, *, time_ms, event_token, item_token=None,
              evidence="replay", process=None, scene=None, handle=None, address=None, actor_epoch=None,
              expected_item_revision=None, parry_capture=None):
        if not self.run or account not in self.players:
            raise Rejected("session_or_player_identity_unavailable")
        if self.origin == "game" and (kind not in self.verified_hooks or evidence != "verified_hook"):
            raise Rejected("verified_event_hook_unavailable")
        if self.origin == "replay" and evidence != "replay":
            raise Rejected("replay_origin_required")
        if not isinstance(event_token, str) or not event_token:
            raise Rejected("authoritative_event_token_required")
        player = self.players[account]
        item = None
        event = {"v": 1, "id": self.run + ":" + event_token, "run": self.run, "team": self.team,
                 "player": player, "type": kind, "time_ms": time_ms, "origin": self.origin, "payload": dict(payload)}
        # All lifecycle changes are guarded by this event ID and committed with
        # their fact, so a duplicated network/hook event cannot transfer twice.
        marker = "ingress:" + event["id"]
        from .protocol import canonical
        with self.ids.store.transaction():
            if kind.startswith("weapon.") or kind=='parry.resolved':
                # A verified creation receipt can originate the managed UUID.
                # No native handle participates; a later pickup without lineage
                # still cannot recreate an unseen item's identity.
                if item_token is None and kind=='weapon.generated':item_token='creation:event:'+event['id']
                if not item_token:raise Rejected("item_creation_token_unavailable")
                item=self.ids.item_id(self.run,item_token)
                if item is None:
                    if kind not in ("weapon.generated","weapon.acquired"):raise Rejected("unknown_item_cannot_infer_lifecycle")
                    item=self.ids.stable("item",self.run,item_token,evidence=evidence)
                event['item']=item
            previous=self.ids.store.db.execute("SELECT body FROM meta WHERE key=?",(marker,)).fetchone()
            saved=json.loads(previous[0]) if previous else None
            if item:
                if saved:
                    if 'item_revision' not in event['payload'] and 'item_revision' in saved['payload']:event['payload']['item_revision']=saved['payload']['item_revision']
                else:
                    revision=self.ids.item(item).get('revision',0)+int(kind in ('weapon.generated','weapon.acquired','weapon.upgraded','weapon.dropped','weapon.transferred'))
                    if 'item_revision' in event['payload'] and event['payload']['item_revision']!=revision:raise Rejected('native_post_event_item_revision_changed')
                    event['payload']['item_revision']=revision
            if actor_epoch is not None:
                if 'actor_epoch' in event['payload'] and event['payload']['actor_epoch']!=actor_epoch:raise Rejected('native_actor_epoch_changed')
                event['payload']['actor_epoch']=actor_epoch
            elif saved and 'actor_epoch' not in event['payload'] and 'actor_epoch' in saved['payload']:
                event['payload']['actor_epoch']=saved['payload']['actor_epoch']
            self.contract.validate(event,"event")
            if previous:
                if previous[0]!=canonical(event):raise Rejected("hook_event_token_payload_collision")
                return event
            if item:
                current = self.ids.item(item)
                if expected_item_revision is not None and current.get('revision',0)!=expected_item_revision:
                    raise Rejected("item_revision_changed")
                if self.origin=='game' and kind in ('weapon.upgraded','weapon.dropped','weapon.transferred','weapon.equipped','parry.resolved') and expected_item_revision is None:
                    raise Rejected("native_item_revision_evidence_unavailable")
                if kind in ("weapon.generated", "weapon.acquired"):
                    if kind=='weapon.generated' and current:raise Rejected("creation_token_reused")
                    if current and current.get("owner") not in (None, player):
                        raise Rejected("acquisition_requires_transfer_evidence")
                    if current and (current['definition'],current['quality'])!=(payload['definition'],payload['quality']):
                        raise Rejected('acquisition_item_metadata_changed')
                    self.ids.update_item(item, owner=None if kind=='weapon.generated' else player, definition=payload["definition"], quality=payload["quality"])
                elif kind == "weapon.upgraded":
                    import sys
                    from .protocol import ROOT
                    rules_path=str(ROOT/'gameplay-core')
                    if rules_path not in sys.path:sys.path.insert(0,rules_path)
                    from gameplay_core import quality,upgrade_transition
                    try:before,_after=upgrade_transition(payload['from_quality'],payload['to_quality'],payload.get('upgrade_route'))
                    except ValueError as exc:raise Rejected('upgrade_route_invalid:'+str(exc)) from None
                    if current.get("owner") != player or quality(current.get("quality")) != before:
                        raise Rejected("upgrade_identity_or_quality_changed")
                    self.ids.update_item(item, owner=player, definition=payload.get("definition", current["definition"]), quality=payload["to_quality"], expected_revision=current["revision"])
                elif kind == "weapon.transferred":
                    if payload['from_player']!=player or payload['to_player'] not in self.players.values() or payload['to_player']==player:
                        raise Rejected("transfer_player_binding_unverified")
                    self.ids.transfer(item, payload["from_player"], payload["to_player"], current["revision"])
                    if payload.get('transfer_token') is not None:
                        self.ids.link_transfer_token(item,self.run,payload['transfer_token'],event['id'],evidence=evidence)
                elif kind == "weapon.dropped":
                    if current.get("owner") != player:
                        raise Rejected("drop_owner_changed")
                    self.ids.update_item(item, owner=None, definition=current["definition"], quality=current["quality"], expected_revision=current["revision"])
                elif kind=='weapon.equipped':
                    if current.get('owner')!=player:raise Rejected("equipment_owner_unverified")
                    if type(payload['held']) is not bool or payload['hand'] not in ('left','right'):raise Rejected("equipment_hand_unverified")
                elif kind=='parry.resolved':self._parry_source(item,player,payload,parry_capture)
            if item and kind not in ('weapon.generated','weapon.dropped','weapon.transferred') and process is not None and scene is not None and handle is not None and address is not None and actor_epoch is not None:
                old=self.ids.bindings.get((process,scene,handle))
                if old and old['item']!=item:raise Rejected('handle_reused_without_invalidation')
            self.ids.store.db.execute("INSERT INTO meta VALUES(?,?)", (marker, canonical(event)))
        if item and kind in ('weapon.upgraded','weapon.dropped','weapon.transferred'):self.ids.unbind_item(item)
        if process is not None and scene is not None:
            self.ids.transition(process, scene)
            if item and kind not in ('weapon.generated','weapon.dropped','weapon.transferred') and handle is not None and address is not None and actor_epoch is not None:
                self.ids.bind(item, handle=handle, address=address, actor_epoch=actor_epoch)
        if kind == "weapon.equipped":
            hand = payload["hand"]
            if payload["held"]:
                self.held[(player, hand)] = item
            else:
                self.held.pop((player, hand), None)
        elif kind in ("weapon.dropped", "weapon.transferred"):
            self.held = {key: value for key, value in self.held.items() if value != item}
        elif kind=='session.end':
            self.held.clear();self.ids.bindings.clear()
        elif kind == "player.died":
            self.held = {key: value for key, value in self.held.items() if key[0] != player}
        return event

    def enemy_defeated(self,account,credit,*,time_ms,event_token,evidence):
        """Normalize qualified receipts or an admitted bounded sandbox candidate."""
        accounts=credit.get('eligible_accounts');enemy=credit.get('spawn_token')
        if credit.get('native_outcome') in ('eligible_kill_trigger','sandbox_test_marker_candidate'):
            enemy=credit.get('settlement_token')
            valid=isinstance(enemy,str) and enemy.startswith('kill-settlement:native-marker:')
        else:valid=credit.get('native_outcome')=='defeat_confirmed' and isinstance(enemy,str) and enemy.startswith('spawn:')
        if not valid:
            raise Rejected('native_defeat_receipt_unavailable')
        if not isinstance(accounts,list) or not accounts or any(a not in self.players for a in accounts) or len(set(accounts))!=len(accounts) or account not in accounts:
            raise Rejected('native_defeat_credit_unavailable')
        return self.event('enemy.defeated',account,{'enemy':enemy,'eligible_players':[self.players[a] for a in accounts]},time_ms=time_ms,event_token=event_token,evidence=evidence)

    def native_revival_scope(self,account,*,process_started,run_binding,evidence):
        """Validate the existing run binding before consuming a native stream."""
        if not self.run or account not in self.players:
            raise Rejected('session_or_player_identity_unavailable')
        if self.origin=='game' and ('player.rescued' not in self.verified_hooks or evidence!='verified_hook'):
            raise Rejected('verified_event_hook_unavailable')
        if self.origin=='replay' and evidence!='replay':raise Rejected('replay_origin_required')
        if (not isinstance(run_binding,dict) or run_binding.get('run_id')!=self.run or
                run_binding.get('account')!=account):raise Rejected('revival_run_binding_mismatch')
        process=run_binding.get('process_started');floor=run_binding.get('clock_origin_ms');base=run_binding.get('clock_base')
        if (type(process)is not int or process<=0 or type(process_started)is not int or process_started!=process or
                type(floor)is not int or floor<0 or type(base)is not int or base<0):
            raise Rejected('revival_source_or_clock_unavailable')
        return floor,base,process

    def native_revival(self,account,record,*,process_started,run_binding,evidence):
        """Normalize a recipient-local native revival using the admitted run clock.

        The producer supplies the authenticated process creation time and
        NativeRunIngress's binding from the same connection. This does not qualify
        an observation hook for game use: normal verified_hooks/evidence admission still applies.
        Both teammate rescue and automatic revival use the recipient's receipt;
        the contributor is deliberately not required or made a second reporter.
        """
        floor,base,process=self.native_revival_scope(account,process_started=process_started,run_binding=run_binding,evidence=evidence)
        from .rescue_observations import describe
        observed=describe(record)
        if not observed['native_hp_recovery'] or observed['recipient_account']!=account:
            raise Rejected('local_native_revival_unavailable')
        entered=observed['entered_ms'];returned=observed['returned_ms'];call=observed['call_id'];thread=record['entry']['thread']
        if (any(type(v)is not int for v in (entered,returned,call,thread)) or
                not floor<=entered<=returned or call<=0 or thread<=0):
            raise Rejected('revival_outside_run_or_invalid_call')
        # Native raw_ordinal is process-long and the hook DLL is pinned.
        token=f'revival:native:{account}:{process}:{thread}:{call}'
        return self.event('player.rescued',account,
            {'rescued_player':self.players[account],'rescue_id':token},
            time_ms=base+returned-floor,event_token=token,evidence=evidence)

    def shield_parry(self,account,item_token,proof,*,time_ms,event_token,evidence,capture=None):
        """Normalize an approved weapon parry skill plus actual melee-success facts.

        The shared contract and a verified native success hook are required.
        B alone owns counting, same-run retention and the configured growth values.
        The method and source-kind names retain their published wire identities;
        approved skills now qualify on non-shields too.
        """
        item=self.ids.item_id(self.run,item_token)
        payload={key:proof.get(key) for key in ('parry_id','success','success_verified','source_kind','source_verified','resolution_kind','skill_id','weapon_type','actor_epoch','source_handle')}
        payload['source_item']=item
        payload.update({key:proof[key] for key in ('binding_epoch','held_slots') if key in proof})
        return self.event('parry.resolved',account,payload,time_ms=time_ms,event_token=event_token,item_token=item_token,evidence=evidence,expected_item_revision=proof.get('item_revision'),parry_capture=capture)

    def _parry_source(self,item,player,proof,capture=None):
        if not isinstance(proof.get('parry_id'),str) or not proof['parry_id'] or proof.get('success') is not True or proof.get('success_verified') is not True or proof.get('source_verified') is not True or proof.get('resolution_kind')!='melee_parry' or proof.get('source_kind')!='shield_parry_skill':
            raise Rejected('native_shield_melee_parry_success_unavailable')
        if self.shield_classifier is None or self.shield_classifier(proof.get('weapon_type'),proof.get('skill_id')).get('status')!='candidate':
            raise Rejected('verified_shield_skill_source_unavailable')
        if capture is not None:
            from .parry_observations import qualified
            native=qualified(capture,[proof['skill_id']])
            if not native or not native['inventory']:raise Rejected('parry_capture_identity_unavailable')
            inventory=native['inventory'];items=inventory['items']
            prefix='creation:native:'+str(self.ids.process)+':'+str(inventory['creation_epoch'])+':'
            captured=[self.ids.item_id(self.run,prefix+str(raw['creation_id'])) if raw['creation_id'] else None for raw in items]
            source=next((captured[i] for i,raw in enumerate(items) if raw['handle']==native['handle']),None)
            hands=dict(zip(('left','right'),(captured[i] for i in native['selected_slots'])))
            if (source!=item or source not in hands.values() or proof.get('held_slots')!=hands or
                proof.get('source_item')!=item or self.ids.item(item).get('owner')!=player or
                any(proof.get(key)!=native[key] for key in ('actor_epoch','skill_id','weapon_type')) or
                proof.get('source_handle')!=native['handle']):
                raise Rejected('parry_capture_equipment_mismatch')
            return
        binding=self.ids.resolve(proof.get('source_handle'))
        if proof.get('source_item')!=item or self.ids.item(item).get('owner')!=player or item not in (self.held.get((player,'left')),self.held.get((player,'right'))) or not binding or binding['item']!=item or binding['actor_epoch']!=proof.get('actor_epoch'):
            raise Rejected('parry_source_equipment_binding_unavailable')
