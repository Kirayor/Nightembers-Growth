"""Connect the trial swords to the normal equipment, combat and HUD reducer."""
from collections import defaultdict
import json
import os
from pathlib import Path
import sys

from gameplay_core import FLOW, GameplayCore
from growth import Affix, Expedition, Weapon
from negative_trial import SELECTION, SPECIAL_SELECTION, focused_ordinary, focused_specials, names, next_cost
from archetypes import capability_set
from negative_pool import eligible, materialize

CONTENT = FLOW.parent / "content-delivery"
sys.path.insert(0, str(CONTENT))
from complete_attachment_resources import resolve_complete_attachment_resources
from native_ordinary_resources import NativeOrdinaryResources

# The sample recipes use the weapons' fixed or default skill, respectively.
SWORD_SKILLS = {2220000: 1055, 2000000: 115}
EQUIPMENT_TRANSIENT = frozenset({
    "native_equipment_projection_changed",
    "native_six_slot_equipment_scope_unavailable",
    "read_only_native_source_has_no_execution_binding",
})


class TrialRules(GameplayCore):
    def __init__(self, path, config=None, **kwargs):
        mode = os.environ.get("NIGHTEMBERS_GROWTH_TRIAL_MODE")
        self.native_costs = mode in ("FirstDropNegatives", "GrowthRelease")
        self.white_sample = mode in ("Sample", "Negatives")
        self.forced_drop = mode == "FirstDropNegatives"
        self.negative_trial = mode == "Negatives" or self.forced_drop
        if config is None and (self.white_sample or self.forced_drop):
            config = json.loads((FLOW.parent / "release-candidate-config.json").read_text(encoding="utf-8-sig"))
            odds = config["reinforcement"]
            for key in ("blessing_to_blue", "blessing_to_purple"):
                odds[key] = {"twilight": 100} if self.forced_drop else {"blessing": 25, "twilight": 75}
            odds["twilight_to_purple"] = {"darknight": 100} if self.forced_drop else {"twilight": 20, "darknight": 80}
        super().__init__(path, config, **kwargs)
        # The journal stores the schema/defaults and each completed decision.
        # Runtime percentages affect future draws only, never journal identity.
        if mode == "GrowthRelease" and config is None:
            from growth_odds import apply_profile
            apply_profile(self.config, Path(__file__).resolve().parents[3] / "Growth.ini")
        if self.negative_trial:
            self.test_costs = names(self.config)
            self.focused_costs = focused_ordinary() if self.forced_drop else {}
            self.selection = None if str(path) == ":memory:" else Path(path).with_name(SELECTION)
            self.db.execute("CREATE TABLE IF NOT EXISTS negative_trial_assignments "
                            "(key TEXT PRIMARY KEY, count INTEGER NOT NULL)")
        Expedition.prepare(self.db)
        self.attachment_ids = json.loads((CONTENT / "attachment-resources.json").read_text(
            encoding="utf-8-sig"))["attachment_ids"]
        self.ordinary = NativeOrdinaryResources(CONTENT / "native-ordinary-catalog.json",
            CONTENT / "profile-readback.json", CONTENT / "identity-resources.json")

    def _action(self, event, player, key, kind, payload, **extra):
        # Native flask events already dispatch these fields on the local phase.
        # Keep replay, other profiles and the separate FP cost unchanged.
        if (self.native_costs and event.get("origin") == "game" and event.get("type") == "flask.used"
                and kind == "ailment.add" and key.startswith("flask_pair:")):
            return
        return super()._action(event, player, key, kind, payload, **extra)

    def _desired(self, player):
        desired, families, ordinary = super()._desired(player)
        if self.native_costs:
            # Passive attachment rows own these penalties. Observations are telemetry only.
            for group in ("poison_rot", "bleed_frost", "sleep_madness"):
                desired.pop("special:" + group, None)
        return desired, families, ordinary

    def removal_subset(self, player, projection, evidence):
        """A slot shuffle or further drops cannot add a new source.

        Only use this for removals. A pending slot could be a returning copy,
        so never count an unresolved handle as empty.
        """
        p = self.state["players"].get(player)
        slots = evidence.get("slots", ())
        if not p or p.get("dead") or len(slots) != 6 or evidence.get("actor_epoch") != p.get("actor_epoch"):
            return False
        known = set(p["slots"].values()) | set(p["residuals"])
        presence = p.get("equipment_presence")
        for row, item in zip(slots, projection["equipment_slots"], strict=True):
            if row["classification"] in ("empty", "unmanaged") and item is None:
                continue
            if (row["classification"] != "managed" or row.get("item") != item or item not in known
                    or self.state["weapons"].get(item, {}).get("owner") != player
                    or (presence is not None and not presence.get(item))):
                return False
        return True

    def equipment_retry_ready(self, backend, intent):
        if (intent["run"], intent["player"]) != backend.scope or not backend.semantic_admitted:
            return False
        actor = (backend.snapshot or {}).get("actor") or {}
        binding = backend.bindings.get(backend.scope, {})
        if not ((intent["kind"] == "effect.remove" and binding.get("removal_subset_verified")) or
                binding.get("equipment_partial_test_basis_verified") or
                (binding.get("equipment_scope_verified") and binding.get("equipment_projection_matches"))):
            return False
        player = self.state["players"].get(intent["player"])
        if (not player or self.run != intent["run"] or self.state["ended"]
                or player["actor_epoch"] is None or player["binding_epoch"] is None):
            return False
        expected = intent["expected"]
        return (actor.get("epoch") == binding.get("actor_epoch") == player["actor_epoch"] == expected.get("actor_epoch")
                and actor.get("binding_epoch") == player["binding_epoch"] == expected.get("binding_epoch")
                and player["epoch"] == expected.get("growth_epoch")
                and self.intent_is_current(intent))

    def _reconcile(self, origin):
        super()._reconcile(origin)
        if not self.native_costs or self.negative_trial or self.state["ended"]:
            return
        # An in-place revival may keep owned effect nodes. The projection was
        # already retired when removal was requested, even if dispatch failed.
        # Re-evaluate only unconfirmed removals still absent from the NEW plan.
        scopes = tuple((player, p["epoch"], p["actor_epoch"], p["binding_epoch"])
                       for player, p in self.state["players"].items())
        if getattr(self, "_cleanup_scope", None) == (self.run, scopes):
            return
        for player, _, actor, binding in scopes:
            if actor is None or binding is None:
                continue
            rows = self.db.execute("""
                SELECT i.source, i.body, i.ack FROM core_intents i
                WHERE i.run=? AND i.player=? AND i.current=1 AND i.origin=?
                AND json_extract(i.body,'$.kind')='effect.remove'
                AND json_extract(i.ack,'$.status')='unsupported'
                AND NOT EXISTS (SELECT 1 FROM core_projection p
                    WHERE p.run=i.run AND p.player=i.player AND p.source=i.source)
                ORDER BY i.ordinal""", (self.run, player, origin)).fetchall()
            for source, body, ack in rows:
                if json.loads(ack).get("reason") not in EQUIPMENT_TRANSIENT:
                    continue
                expected = json.loads(body)["expected"]
                if self._action_scope_current(expected, self.state["players"][player]):
                    continue
                self._new_intent(player, source, "effect.remove", dict(logical_key=source), origin)
        self._cleanup_scope = self.run, scopes

    def _decision(self, key, request, draw):
        if self.negative_trial and key.startswith("upgrade:") and request.get("to_quality") in (1, 2):
            item = key[len("upgrade:"):].rsplit(":", 1)[0]
            weapon = self.state["weapons"].get(item)
            if (self.forced_drop and weapon and weapon.get("baseline_personal")
                    and request["kind"] == "twilight" and request["to_quality"] == 2):
                return super()._decision(key, request, lambda: self._test_darknight(weapon))
            if (weapon and weapon.get("baseline_personal") and (self.forced_drop or weapon.get("definition") in (2000000, 2000001))
                    and request["kind"] == "blessing"):
                # The base class invokes this only for a new decision, inside its
                # transaction. A replay returns its saved result without advancing.
                return super()._decision(key, request, lambda: self._test_upgrade(weapon, request["to_quality"]))
        return super()._decision(key, request, draw)

    def _test_darknight(self, weapon):
        pool = self.config["specialNegativePool"]
        selection = self.selection.with_name(SPECIAL_SELECTION) if self.selection else None
        key = next_cost(self.db, focused_specials() if self.forced_drop else pool["keys"], selection)
        config = dict(self.config, specialNegativePool=dict(pool, keys=[key]))
        affix = weapon["affix"]
        return self._affix(affix["archetype"], "darknight", 2, weapon["capabilities"], affix, config=config)

    def _test_upgrade(self, weapon, tier):
        affix = weapon["affix"]
        caps = weapon["capabilities"]
        family = affix["archetype"]
        candidates = {n.key: n for n in eligible(self.descriptors[str(family)], capability_set(caps), self.config)}
        testable = [key for key in self.test_costs if key in candidates]
        if self.forced_drop:
            testable = [key for key in testable if key in self.focused_costs] or testable
        if testable:
            key = next_cost(self.db, testable, self.selection)
            ordinary = materialize(candidates[key], tier, self.config)
            affix = dict(affix, ordinary=ordinary)
        return self._affix(family, "twilight", tier, caps, affix)

    def _weapon_affix(self, w):
        a, tier = w["affix"], w["affix_quality"]
        keys = resolve_complete_attachment_resources(a, tier, self.attachment_ids)
        costs = [self.attachment_ids[k] for k in keys[1:]]
        ordinary = (a.get("ordinary") or {}).get("key", "")
        if ordinary.startswith("native."):
            costs.insert(0, self.ordinary.project_entries[ordinary, a['ordinary']['quality']]["attachment_id"])
        family = str(a["archetype"]).zfill(2)
        return Affix(family, a["kind"], tuple(costs))

    def _replay_base(self, run):
        self.db.execute("DELETE FROM weapons WHERE run=?", (run,))
        self.db.execute("DELETE FROM receipts WHERE run=?", (run,))
        self.db.execute("DELETE FROM expeditions WHERE run=?", (run,))
        return super()._replay_base(run)

    def _reduce(self, event):
        kind, user, eid = event["type"], event["player"], event["id"]
        weapons = self.state["weapons"]
        item = event.get("item")
        before = {}
        if kind in ("growth.native_trigger", "enemy.defeated", "parry.resolved"):
            before = {i: w.get("growth", 0) for i, w in weapons.items() if w.get("baseline_personal")}
        fresh = kind == "weapon.acquired" and item not in weapons
        super()._reduce(event)
        if event.get("origin") == "game":
            from pickup_continuity import observe
            observe(self, event)
            if kind == "resource.changed":
                self._confirm_returns(event)
        if kind == "session.end":
            Expedition(self.db, self.run, joined=True).finish()
            return
        if before:
            # The existing reducer has already checked event-time equipment, trigger and ownership.
            credited = defaultdict(list)
            for i, stacks in before.items():
                w = weapons[i]
                if w.get("growth", 0) > stacks and w["owner"] is not None:
                    credited[w["owner"]].append(i)
            if credited:
                run = Expedition(self.db, self.run, joined=True)
                for player, items in credited.items():
                    run.credit(player, eid, items)
                    for i in items:
                        weapons[i]["growth"] = run.held_stacks(player, i)
        w = weapons.get(item)
        if not w or not w.get("affix"):
            return
        definition = w.get("definition")
        base = definition - definition % 100 if isinstance(definition, int) else None
        if kind == "weapon.acquired":
            loadout = event["payload"].get("native_loadout")
            if loadout is not None:
                skill = loadout["skill"]
                spells = list(loadout["spells"])
                while spells and spells[-1] == -1:
                    spells.pop()
            elif base == 2220000 or (self.white_sample and base == 2000000):
                # Pre-loadout journals only registered these two fixed sample recipes.
                skill = w["capabilities"].get("weapon_skill_id")
                if skill is None:
                    skill = SWORD_SKILLS[base]
                spells = []
            else:
                return
            run = Expedition(self.db, self.run, joined=True)
            run.observe_drop(item, Weapon(definition, w["quality"], skill if skill >= 0 else None,
                                          tuple(spells), self._weapon_affix(w)))
            run.pickup(user, item, eid)
            w.pop("local_drop", None)
            if fresh and loadout is not None and ":native-receipt:" in eid:
                self._recover_local_return(event, w)
            w["baseline_personal"] = True
            self._holder_view(run, item, w, user)
        elif w.get("baseline_personal") and kind in ("weapon.dropped", "weapon.transferred", "weapon.upgraded"):
            run = Expedition(self.db, self.run, joined=True)
            if kind == "weapon.dropped":
                run.drop(user, item, eid)
                if ":transfer:native:" in eid and w.get("dropped_by") == user:
                    w["local_drop"] = [user, event["time_ms"], event["payload"].get("actor_epoch")]
            elif kind == "weapon.transferred":
                w.pop("local_drop", None)
                target = event["payload"]["to_player"]
                run.pickup(target, item, eid)
                self._holder_view(run, item, w, target)
            elif w["definition"] is not None:
                run.reinforce(user, item, eid, definition=definition, quality=w["quality"], affix=self._weapon_affix(w))
                if w["owner"] == user:
                    w.setdefault("baseline_floors", {})[user] = dict(w.get("growth_floor", {}))

    def _recover_local_return(self, event, fresh):
        # Some native drops have no pickup UID. Only reconcile one confirmed,
        # unclaimed local match. A normal pickup of a known ID bypasses this.
        user, new = event["player"], event["item"]
        epoch = event["payload"].get("actor_epoch")
        if epoch is None:
            return
        matches = []
        for old, prior in self.state["weapons"].items():
            drop = prior.get("local_drop")
            if not drop or drop[0] != user or drop[2] != epoch or prior.get("owner") is not None:
                continue
            if event["time_ms"] < drop[1]:
                continue
            if prior.get("affix") != fresh["affix"] or prior.get("affix_quality") != fresh["affix_quality"]:
                continue
            if self.db.execute("""SELECT 1 FROM weapons a JOIN weapons b ON a.run=b.run
                AND a.definition=b.definition AND a.quality=b.quality AND a.skill IS b.skill
                AND a.spells=b.spells AND a.affix=b.affix
                WHERE a.run=? AND a.instance=? AND a.holder IS NULL AND b.instance=? AND b.holder=?""",
                (self.run, old, new, user)).fetchone():
                matches.append((old, prior))
        if len(matches) != 1:
            return
        old, prior = matches[0]
        pending = self.state["players"][user].setdefault("pending_returns", {})
        pending.setdefault(old, {})[new] = event["time_ms"]

    def _confirm_returns(self, event):
        user, data = event["player"], event["payload"]
        pending = self.state["players"][user].get("pending_returns")
        slots = data.get("equipment_slots")
        if not pending or not isinstance(slots, list) or len(slots) != 6:
            return
        weapons = self.state["weapons"]
        for old, candidates in list(pending.items()):
            prior = weapons[old]
            drop = prior.get("local_drop")
            if (not drop or drop[0] != user or drop[2] != data.get("actor_epoch")
                    or prior.get("owner") is not None):
                pending.pop(old)
                continue
            seen = [i for i, ts in candidates.items() if i in slots and ts >= drop[1]]
            if not seen:
                continue
            pending.pop(old)
            prior.pop("local_drop", None)
            if len(seen) != 1 or old in slots:
                continue
            new = seen[0]
            fresh = weapons[new]
            if (fresh.get("owner") != user or fresh.get("local_return_from")
                    or fresh.get("affix") != prior.get("affix") or fresh.get("quality") != prior.get("quality")):
                continue
            self._move_return(user, old, prior, new, fresh)

    def _move_return(self, user, old, prior, new, fresh):
        moved = self.db.execute("""UPDATE personal_growth SET instance=?
            WHERE run=? AND instance=? AND player=? AND stacks>0 AND NOT EXISTS
            (SELECT 1 FROM personal_growth WHERE run=? AND instance=? AND player=?)""",
            (new, self.run, old, user, self.run, new, user))
        if moved.rowcount == 1:
            fresh["local_return_from"] = old
            fresh.setdefault("baseline_floors", {})[user] = prior.get("baseline_floors", {}).pop(user, {})
            prior["growth"] = 0
            self._holder_view(Expedition(self.db, self.run, joined=True), new, fresh, user)
            fresh["pickup_base_growth"] = fresh["growth"]

    @staticmethod
    def _holder_view(run, item, w, player):
        w["growth"] = run.held_stacks(player, item)
        w["growth_floor"] = dict(w.get("baseline_floors", {}).get(player, {}))
