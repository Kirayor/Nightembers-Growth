"""Contract event -> B rules -> durable decisions -> identity-checked application."""
import json

from .backend import Stale, Unavailable
from .identity import Identities
from .protocol import Contract, Rejected, canonical


class Bridge:
    def __init__(self, store, rules, backend, contract=None, intent_dispatch=None):
        self.store, self.rules, self.backend = store, rules, backend
        self.contract = contract or Contract()
        self.identities = Identities(store)
        self.views = {}
        self.closed = False
        self.intent_dispatch = intent_dispatch
        self.rules_authority = True

    def _ack(self, intent, status, *, reason=None, observed=None):
        ack = {"intent_id": intent["id"], "status": status, "origin": self.backend.origin}
        if reason:
            ack["reason"] = reason
        if observed is not None:
            ack["observed"] = observed
        logger=getattr(self,'playtest_log',None)
        if logger is not None:
            logger.receipt(intent,ack)
            event=getattr(self.backend,'active_flask_event',None)
            if event and intent['kind'] in ('ailment.add','resource.delta') and intent.get('expected',{}).get('event_time_ms')==event['run_ms']:
                payload=intent['payload']
                logger.flask_trace(event,'receipt',effect=payload.get('ailment') or payload.get('resource'),
                                   status=ack['status'],reason=ack.get('reason'))
        return ack

    def note_revision(self, intent):
        """Record only an authoritative decision/validated forwarded intent."""
        revision = intent.get("expected", {}).get("source_revision")
        if revision is None:
            return
        if type(revision) is not int or not 0 < revision < 2**63:
            raise Rejected("invalid_source_revision")
        expected=intent.get("expected",{})
        scope={key:expected[key] for key in ("growth_epoch","actor_epoch","binding_epoch") if key in expected}
        previous=self.store.db.execute("SELECT revision,body FROM authority_scopes WHERE run=? AND player=?",(intent["run"],intent["player"])).fetchone()
        if not previous or revision>previous[0]:
            self.store.db.execute("INSERT OR REPLACE INTO authority_scopes VALUES(?,?,?,?)",(intent["run"],intent["player"],revision,canonical(scope)))
            cancel=getattr(self.backend,"cancel",None)
            if cancel and (not previous or previous[1]!=canonical(scope)):
                for pending in self.store.pending():
                    old=json.loads(pending["body"])
                    if old["run"]==intent["run"] and old["player"]==intent["player"] and any(old.get("expected",{}).get(key)!=value for key,value in scope.items()):
                        try:cancel(old)
                        except (OSError,Unavailable):pass
        key = (intent["run"], intent["player"], intent["source_key"])
        row = self.store.db.execute("SELECT revision,intent FROM source_heads WHERE run=? AND player=? AND source=?", key).fetchone()
        if row and row[0] == revision and row[1] != intent["id"]:
            raise Rejected("source_revision_identity_collision")
        if not row or revision > row[0]:
            self.store.db.execute("INSERT OR REPLACE INTO source_heads VALUES(?,?,?,?,?)", (*key, revision, intent["id"]))
            fence = getattr(self.backend, "fence", None)
            if fence:
                fence(intent)

    def has_confirmed_receipt(self, intent):
        row=self.store.db.execute("SELECT body,ack FROM intents WHERE id=?",(intent["id"],)).fetchone()
        if not row:return False
        if row["body"]!=canonical(intent):raise Rejected("message_id_payload_collision")
        if not row["ack"]:return False
        ack=json.loads(row["ack"])
        return ack["origin"]==self.backend.origin and ack["status"] in ("applied","already_applied")

    def current_rejection(self, intent, *, execution=True):
        saved=self.store.db.execute("SELECT body FROM authority_scopes WHERE run=? AND player=?",(intent["run"],intent["player"])).fetchone()
        if saved:
            scope=json.loads(saved[0]);expected=intent.get("expected",{})
            if any(expected.get(key)!=value for key,value in scope.items()):
                cancel=getattr(self.backend,"cancel",None)
                if cancel:
                    try:cancel(intent)
                    except (OSError,Unavailable):pass
                return self._ack(intent,"stale",reason="intent_superseded_by_authority_lifecycle")
        checker = getattr(self.rules, "intent_is_current", None) if self.rules_authority else None
        revision = intent.get("expected", {}).get("source_revision")
        if revision is not None:
            row = self.store.db.execute("SELECT revision,intent FROM source_heads WHERE run=? AND player=? AND source=?", (intent["run"],intent["player"],intent["source_key"])).fetchone()
            if row and (revision < row[0] or (revision == row[0] and intent["id"] != row[1])):
                cancel=getattr(self.backend,"cancel",None)
                if cancel:
                    try:cancel(intent)
                    except (OSError,Unavailable):pass
                return self._ack(intent,"stale",reason="intent_superseded_by_authority_revision")
            if not checker and not row:
                return self._ack(intent,"unsupported",reason="authoritative_source_revision_unavailable")
        if execution and checker and not checker(intent):
            cancel=getattr(self.backend,"cancel",None)
            if cancel:
                try:cancel(intent)
                except (OSError,Unavailable):pass
            return self._ack(intent,"stale",reason="intent_superseded_by_gameplay_state")
        return None

    def dispatch(self, intent, *, now_ms):
        from .team_growth_handover import fence
        shared=getattr(self,'shared_executor',None)
        if fence(self.store,intent['run']) and not (shared and shared.can_apply(intent)):
            return self._ack(intent,'stale',reason='team_growth_handover_stopped')
        if self.intent_dispatch is None:
            return self.apply(intent,now_ms=now_ms)
        rejected = self.current_rejection(intent,execution=not self.has_confirmed_receipt(intent))
        if rejected:
            return rejected
        return self.intent_dispatch(intent, now_ms=now_ms)

    def _verified(self, intent, receipt, epoch=None):
        if not isinstance(receipt, dict) or not receipt.get("verified"):
            raise RuntimeError("application_readback_not_verified")
        for field in ("run", "player"):
            if receipt.get(field) != intent[field]:
                raise Stale("postflight_" + field + "_changed")
        if receipt.get("origin") != self.backend.origin:
            raise RuntimeError("receipt_origin_mismatch")
        if epoch is not None and receipt.get("actor_epoch") != epoch:
            raise Stale("postflight_actor_epoch_changed")
        if "observed" not in receipt:
            raise RuntimeError("postflight_observation_missing")
        return receipt

    def apply(self, intent, *, now_ms):
        from .team_growth_handover import fence
        shared=getattr(self,'shared_executor',None)
        if fence(self.store,intent['run']) and not (shared and shared.can_apply(intent)):
            return self._ack(intent,'stale',reason='team_growth_handover_stopped')
        self.contract.validate(intent, "intent")
        if self.closed:
            return self._ack(intent, "stale", reason="bridge_closed")
        # A confirmed receipt is not permission to execute again. Check scope
        # and source version first, then reconcile its actual current output;
        # B's execution guard intentionally rejects already-confirmed IDs.
        rejected = self.current_rejection(intent,execution=False)
        if rejected:
            return rejected
        row = self.store.put_message("intents", intent)
        if row and row["state"] == "complete":
            previous = json.loads(row["ack"])
            if previous["status"] in ("applied", "already_applied"):
                receipt = self.backend.reconcile(intent)
                if receipt is None:
                    return self._ack(intent, "stale", reason="previous_application_no_longer_observable")
                try:
                    self._verified(intent, receipt)
                except (Stale, RuntimeError) as exc:
                    return self._ack(intent, "stale", reason=str(exc))
                return self._ack(intent, "already_applied", observed=receipt["observed"])
            if previous["status"] != "unsupported":
                return previous
        if (row and row["state"]=="uncertain" and intent["kind"]=="attachment.replace"
                and json.loads(row["ack"] or "{}").get("reason")=="native_phase_preflight_stale"):
            # Older helpers stored an explicitly finished stale ticket as uncertain.
            pending=self._ack(intent,"unsupported",reason="native_attachment_readback_pending")
            self.store.db.execute("UPDATE intents SET state='complete',ack=? WHERE id=? AND state='uncertain'",
                                  (canonical(pending),intent["id"]))
            row=self.store.put_message("intents",intent)
        if row and row["state"] in ("applying", "uncertain"):
            receipt = self.backend.reconcile(intent)
            if receipt is None:
                return self._ack(intent, "failed", reason="previous_application_outcome_unknown_no_retry")
            try:
                self._verified(intent, receipt)
            except (Stale, RuntimeError) as exc:
                return self._ack(intent, "failed", reason=str(exc))
            ack = self._ack(intent, "already_applied", observed=receipt["observed"])
            self.store.db.execute("UPDATE intents SET state='complete',ack=? WHERE id=?", (canonical(ack), intent["id"]))
            return ack
        rejected=self.current_rejection(intent)
        if rejected:return rejected
        if not self.store.claim_intent(intent["id"]):
            return self._ack(intent, "failed", reason="another_application_owns_intent")
        started = False
        try:
            clock = self.store.db.execute("SELECT body FROM meta WHERE key=?", ("run-clock:" + intent["run"],)).fetchone()
            now_ms = max(now_ms, int(clock[0]) if clock else now_ms)
            if intent.get("expires_at_ms") is not None and now_ms >= intent["expires_at_ms"]:
                raise Stale("intent_expired")
            context = self.backend.context(intent["run"], intent["player"])
            # A resident refresh may advance the verified run clock while this
            # context is obtained. Recheck before any event-local native debit.
            latest=self.store.db.execute("SELECT body FROM meta WHERE key=?",("run-clock:"+intent['run'],)).fetchone()
            if latest:now_ms=max(now_ms,int(latest[0]))
            expected = intent.get("expected", {})
            if intent["payload"].get("requires"):
                raise Unavailable("unresolved_intent_requirements")
            if intent["kind"] in ("resource.delta", "ailment.add") and expected.get("event_time_ms", now_ms) < now_ms:
                raise Stale("event_local_action_is_historical")
            snapshot = getattr(self.rules, "snapshot", None)
            if self.rules_authority and snapshot and any(key in expected for key in ("growth_epoch", "binding_epoch")):
                state = snapshot(intent["run"], intent["player"])
                for key in ("growth_epoch", "binding_epoch"):
                    if key in expected and expected[key] != state.get(key):
                        raise Stale(key + "_changed")
            if expected.get("actor_epoch", context["actor_epoch"]) != context["actor_epoch"]:
                raise Stale("actor_epoch_changed")
            if intent.get("item"):
                item = self.identities.item(intent["item"])
                if item.get("owner") != intent["player"]:
                    raise Stale("item_owner_changed")
                if expected.get("item_revision", item.get("revision")) != item.get("revision"):
                    raise Stale("item_revision_changed")
            if intent["kind"] in ("effect.upsert", "attachment.replace"):
                if not context.get("legacy_output_suppressed"):
                    raise Unavailable("old_listener_or_native_output_not_suppressed")
                if not context.get("isolated_effects"):
                    raise Unavailable("actor_isolation_not_verified")
            started = True
            receipt = self.backend.execute(intent, context)
            self._verified(intent, receipt, context["actor_epoch"])
            ack = self._ack(intent, "applied", observed=receipt["observed"])
        except Unavailable as exc:
            ack = self._ack(intent, "unsupported", reason=str(exc))
        except (Stale, Rejected) as exc:
            ack = self._ack(intent, "stale", reason=str(exc))
        except Exception as exc:
            ack = self._ack(intent, "failed", reason=str(exc))
        uncertain = started and ack["status"] not in ("applied", "unsupported")
        self.store.db.execute("UPDATE intents SET state=?,ack=? WHERE id=?", ("uncertain" if uncertain else "complete", canonical(ack), intent["id"]))
        if ack["status"] == "applied":
            rejected = self.current_rejection(intent,execution=False)
            if rejected:
                return rejected  # preserve verified historical receipt in journal
        return ack

    def handle_event(self, event, *, defer_dispatch=False):
        shared=getattr(self,'shared_executor',None)
        if shared:
            if self.closed:raise Rejected('bridge_closed')
            return shared.handle_event(event,defer_dispatch=defer_dispatch)
        from .team_growth_handover import fence
        if fence(self.store,event['run']):raise Rejected('team_growth_handover_stopped')
        if self.closed:
            raise Rejected("bridge_closed")
        if not self.rules_authority:
            raise Rejected("only_team_authority_runs_gameplay_rules")
        self.contract.validate(event, "event")
        if event["origin"] != self.backend.origin:
            raise Rejected("event_backend_origin_mismatch")
        if event["origin"] == "game" and event["type"] not in self.backend.game_events:
            return {"intents": [], "views": {}, "acks": [], "status": "unsupported", "reason": "verified_game_hook_unavailable"}
        previous = self.store.put_message("events", event)
        if previous and previous["result"]:
            decisions = json.loads(previous["result"])
        else:
            # B owns random draws and its own idempotent state. Its result is saved
            # before any effect can be applied, including all team fan-out intents.
            decisions = self.rules.handle_event(event)
            if not isinstance(decisions, dict) or any(k not in decisions for k in ("intents", "views", "status")):
                raise Rejected("gameplay_result_contract_mismatch")
            with self.store.transaction():
                for intent in decisions["intents"]:
                    self.contract.validate(intent, "intent")
                    if intent["run"] != event["run"]:
                        raise Rejected("intent_run_mismatch")
                    self.store.put_message("intents", intent)
                    # Register all source versions before dispatching any of the
                    # decisions, including removals and attachment replacements.
                    self.note_revision(intent)
                self.store.db.execute("UPDATE events SET state='decided',result=? WHERE id=?", (canonical(decisions), event["id"]))
        views = decisions["views"]
        if isinstance(views, list):
            for view in views:
                if isinstance(view, dict) and view.get("run") and view.get("player"):
                    self.views[(view["run"], view["player"])] = view
        else:
            self.views[(event["run"], event["player"])] = views
        clock_key = "run-clock:" + event["run"]
        row = self.store.db.execute("SELECT body FROM meta WHERE key=?", (clock_key,)).fetchone()
        clock = max(event["time_ms"], int(row[0]) if row else event["time_ms"])
        self.store.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (clock_key, str(clock)))
        # Historical identity reconciliation records the same B decision, but
        # waits for a current binding/equipment basis before native execution.
        acks = [] if defer_dispatch else [self.dispatch(intent, now_ms=event["time_ms"]) for intent in decisions["intents"]]
        # B may expose acknowledge to surface native failures; it must not redraw.
        acknowledge = getattr(self.rules, "acknowledge", None)
        if acknowledge:
            for ack in acks:
                previous_ack = self.store.db.execute("SELECT ack FROM intents WHERE id=?", (ack["intent_id"],)).fetchone()
                if previous_ack and previous_ack[0] and json.loads(previous_ack[0])["status"] in ("applied", "already_applied") and ack["status"] not in ("applied", "already_applied"):
                    continue  # report stale current observation without downgrading historical receipt
                acknowledge(ack)
        self.store.db.execute("UPDATE events SET state='complete' WHERE id=?", (event["id"],))
        return dict(decisions, acks=acks)

    def recover(self, now_ms):
        return [self.dispatch(json.loads(row["body"]), now_ms=now_ms) for row in self.store.pending()]

    def telemetry(self, run, player):
        view = self.views.get((run, player)) or {}
        snapshot = getattr(self.rules, "snapshot", None)
        if snapshot:
            try:
                view = snapshot(run, player)
            except ValueError:
                pass
        try:
            observation = self.backend.observe(run, player)
        except (Stale, Unavailable) as exc:
            from .protocol import actual_observation
            observation = dict(actual_observation(None, reason=str(exc)), selected_item={"item": None, "reason": str(exc)}, active_effects=None)
        capabilities = self.backend.capabilities(self.contract)
        return {"v": 1, "origin": self.backend.origin, "status": "replay" if self.backend.origin == "replay" else "connected" if capabilities.get("callable") else "unavailable",
                "run": run, "player": player, **observation,
                "family_growth": view.get("family_growth"), "family_growth_events":view.get("family_growth_events"), "weapons": view.get("weapons"),
                "growth_scope":view.get("growth_scope"),"item_growth":view.get("item_growth"),"family_benefits":view.get("family_benefits"),
                "planned_effects": view.get("active_effects"), "blocked_effects": view.get("blocked_effects"),
                "pending_intents": [{"id": row["id"], "state": row["state"]} for row in self.store.pending()],
                "capabilities": capabilities}

    def close(self):
        self.closed = True
        # Actual host cleanup must remove only our actor-owned instances on the
        # game thread. A lost process never causes blind writes to old pointers.
        return self.backend.close()
