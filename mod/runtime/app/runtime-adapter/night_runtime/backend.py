"""Effect execution boundary. The built-in game backend is deliberately unbound.

Replay implements the complete mechanical interface without claiming a game ack.
Real writes require an in-process host binding and matching readback evidence.
"""
import copy
import json
from pathlib import Path

from .protocol import ROOT, Rejected, actual_observation


class Unavailable(RuntimeError):
    pass


class Stale(RuntimeError):
    pass


class Slots:
    """Per-actor logical resources, reused in place and bounded independently of kills."""
    def __init__(self, capacity=96):
        self.capacity = capacity
        self.actors = {}

    def reserve(self, actor, key):
        slots = self.actors.setdefault(actor, {})
        if key in slots:
            return slots[key]
        used = set(slots.values())
        if len(used) == self.capacity:
            raise Unavailable("actor_effect_slot_capacity_exhausted")
        slot = next(i for i in range(self.capacity) if i not in used)
        slots[key] = slot
        return slot

    def release(self, actor, key):
        self.actors.get(actor, {}).pop(key, None)

    def invalidate(self, actor):
        self.actors.pop(actor, None)


class UnboundGame:
    origin = "game"
    game_events = frozenset()

    def __init__(self, route=None):
        path = Path(route) if route else ROOT / "reinforcement-flow/observations/native-effect-route.json"
        self.route = json.loads(path.read_text(encoding="utf-8-sig"))
        # A JSON callable=true cannot establish a game-thread callback or ABI.
        self.bound = False

    def context(self, run, player):
        raise Unavailable("live_actor_and_game_thread_binding_unavailable")

    def execute(self, intent, context):
        raise Unavailable("native_route_static_only_callable_false")

    def reconcile(self, intent):
        return None

    def observe(self, run, player):
        return dict(actual_observation(None), selected_item={"item": None, "reason": "selection_binding_unverified"},
                    active_effects=None, active_effects_reason="actor_activation_unverified")

    def capabilities(self, contract):
        return {"events": {key: {"available": False, "reason": "verified_game_hook_unavailable"} for key in contract.spec["event"]["types"]},
                "native_effects": False, "attachment_replace": False, "actor_isolated_effects": False,
                "same_version_coop": False, "actual_attributes": False,
                "static_route": self.route.get("status"), "callable": False}

    def close(self):
        return {"removed": [], "unavailable": "native_host_unbound"}


class ReplayBackend:
    origin = "replay"

    def __init__(self, *, slot_capacity=96):
        self.actors = {}
        self.effects = {}
        self.attachments = {}
        self.receipts = {}
        self.current_outputs = {}
        self.slots = Slots(slot_capacity)
        self.calls = 0

    def actor(self, run, player, epoch=1, *, resources=None, attributes=None, ailments=None):
        key = (run, player)
        old = self.actors.get(key)
        if old and old["actor_epoch"] != epoch:
            for effect in list(self.effects):
                if effect[:2] == key:
                    del self.effects[effect]
            self.current_outputs = {k:v for k,v in self.current_outputs.items() if k[:2] != key}
            self.slots.invalidate(key)
        self.actors[key] = {"run": run, "player": player, "actor_epoch": epoch,
                            "legacy_output_suppressed": True, "isolated_effects": True,
                            "resources": copy.deepcopy(resources or {}), "actual_attributes": copy.deepcopy(attributes or {}),
                            "ailments": copy.deepcopy(ailments or {})}

    def context(self, run, player):
        try:
            return copy.deepcopy(self.actors[(run, player)])
        except KeyError:
            raise Stale("actor_not_present") from None

    def execute(self, intent, context):
        current = self.context(intent["run"], intent["player"])
        if current["actor_epoch"] != context["actor_epoch"]:
            raise Stale("actor_epoch_changed_before_apply")
        actor = (intent["run"], intent["player"])
        key = (*actor, intent["source_key"])
        payload = copy.deepcopy(intent["payload"])
        kind = intent["kind"]
        if kind == "effect.upsert":
            slot = self.slots.reserve(actor, intent["source_key"])
            self.effects[key] = payload
            observed = {"effect": payload, "slot": slot, "present": True}
        elif kind == "effect.remove":
            self.effects.pop(key, None)
            self.slots.release(actor, intent["source_key"])
            observed = {"present": False}
        elif kind == "resource.delta":
            resource, delta = payload.get("resource"), payload.get("delta")
            if resource not in current["resources"] or type(delta) is not int:
                raise Unavailable("resource_value_unavailable")
            target = self.actors[actor]["resources"][resource]
            before = target["current"]
            if "expected_current" in payload and payload["expected_current"] != before:
                raise Stale("resource_precondition_changed")
            after = before + delta
            if after < 0 or (resource != "runes" and after > target["maximum"]):
                raise Stale("resource_delta_outside_bounds")
            target["current"] = after
            observed = {"resource": resource, "before": before, "after": after}
        elif kind == "ailment.add":
            ailment, amount = payload.get("ailment"), payload.get("amount")
            target = self.actors[actor]["ailments"].get(ailment)
            if target is None or not isinstance(amount, (float, int)) or amount < 0:
                raise Unavailable("ailment_state_unavailable")
            # Skip-active policy is selected by B. A enforces the supplied precondition.
            if payload.get("skip_active") and target["active"]:
                raise Stale("ailment_already_active")
            if payload.get("expected_threshold", target["threshold"]) != target["threshold"] or payload.get("expected_active", target["active"]) != target["active"]:
                raise Stale("ailment_precondition_changed")
            target["buildup"] = target.get("buildup", 0) + amount
            observed = {"ailment": ailment, "buildup": target["buildup"]}
        elif kind == "attachment.replace":
            if not intent.get("item"):
                raise Stale("attachment_requires_durable_item")
            self.attachments[intent["item"]] = payload
            observed = {"item": intent["item"], "attachments": payload}
        elif kind == "display.update":
            observed = {"display": payload}
        else:
            raise Unavailable("intent_kind_unavailable")
        self.calls += 1
        if kind in ("effect.upsert", "effect.remove", "attachment.replace", "display.update"):
            self.current_outputs[key] = intent["id"]
        receipt = {"verified": True, "run": intent["run"], "player": intent["player"],
                   "actor_epoch": context["actor_epoch"], "origin": "replay", "observed": observed}
        self.receipts[intent["id"]] = receipt
        return copy.deepcopy(receipt)

    def reconcile(self, intent):
        receipt = self.receipts.get(intent["id"])
        actor = self.actors.get((intent["run"], intent["player"]))
        if receipt and actor and actor["actor_epoch"] == receipt["actor_epoch"]:
            key=(intent["run"],intent["player"],intent["source_key"])
            kind=intent["kind"]
            if kind in ("effect.upsert","effect.remove","attachment.replace","display.update") and self.current_outputs.get(key)!=intent["id"]:
                return None
            if kind=="effect.upsert" and self.effects.get(key)!=intent["payload"]:return None
            if kind=="effect.remove" and key in self.effects:return None
            if kind=="attachment.replace" and self.attachments.get(intent.get("item"))!=intent["payload"]:return None
            return copy.deepcopy(receipt)
        return None

    def observe(self, run, player):
        data = self.context(run, player)
        return dict(actual_observation(data, verified=True, reason="replay_value_not_supplied"),
                    active_effects=[{"source_key": key[2], "fields": copy.deepcopy(value.get("fields",{})), "origin": "replay",
                                     **{name:copy.deepcopy(value[name]) for name in ("logical_key","filters","sources") if name in value}}
                                    for key, value in self.effects.items() if key[:2] == (run, player)],
                    selected_item={"item": None, "reason": "replay_selection_not_supplied"})

    def capabilities(self, contract):
        return {"events": {key: {"available": True, "origin": "replay"} for key in contract.spec["event"]["types"]},
                "native_effects": False, "attachment_replace": "replay", "actor_isolated_effects": "replay",
                "same_version_coop": "transport-only-unverified-in-game", "actual_attributes": "replay", "callable": False}

    def close(self):
        self.effects.clear()
        self.attachments.clear()
        self.slots.actors.clear()
        return {"removed": "replay_effects", "origin": "replay"}
