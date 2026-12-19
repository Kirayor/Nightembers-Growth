"""Recover independent interrupted local drops when the native transfer stream is silent."""
from growth import Expedition

WINDOW_MS = 10000


def observe(core, event):
    kind, data = event["type"], event["payload"]
    if kind not in ("resource.changed", "weapon.acquired", "weapon.transferred", "weapon.dropped"):
        return
    user, now = event["player"], event["time_ms"]
    player = core.state["players"][user]
    trace = player.setdefault("pickup_trace", {})
    weapons = core.state["weapons"]
    gaps = trace.setdefault("missing", {})
    if kind in ("weapon.transferred", "weapon.dropped"):
        # Only the item covered by the native transfer is resolved.
        item = event.get("item")
        gaps.pop(item, None)
        for gap in gaps.values():
            gap["new"].pop(item, None)
        return
    if kind == "weapon.acquired":
        item = event["item"]
        if (not weapons.get(item, {}).get("baseline_personal") and
                data.get("native_loadout") and data.get("actor_epoch") == trace.get("epoch")):
            for gap in gaps.values():
                if 0 <= now - gap["time"] <= WINDOW_MS:
                    gap["new"][item] = now
        return
    slots = data.get("equipment_slots")
    if not isinstance(slots, list) or len(slots) != 6:
        return
    epoch = data.get("actor_epoch")
    previous = trace.get("slots")
    if epoch is None or epoch != trace.get("epoch"):
        trace.clear()
        previous = None
    trace.update(slots=list(slots), epoch=epoch)
    if not previous:
        return
    before = {x for x in previous if x}
    after = {x for x in slots if x}
    for old, gap in list(gaps.items()):
        if old in after or not 0 <= now-gap["time"] <= WINDOW_MS:
            gaps.pop(old)
    for old in sorted(before - after):
        w = weapons.get(old, {})
        if w.get("baseline_personal") and w.get("growth", 0) and w.get("owner") == user:
            gaps[old] = dict(time=now, new={})
    for new in sorted(after - before):
        if any(new in candidates for candidates in player.get("pending_returns", {}).values()):
            continue
        for old, gap in list(gaps.items()):
            if new in gap["new"] and _recover(core, event, old, new):
                gaps.pop(old)
                break


def _recover(core, event, old, new):
    user = event["player"]
    player = core.state["players"][user]
    weapons = core.state["weapons"]
    prior, fresh = weapons.get(old, {}), weapons.get(new, {})
    if (not fresh.get("baseline_personal") or fresh.get("growth", 0) or
            prior.get("owner") != user or fresh.get("owner") != user or
            prior.get("affix") != fresh.get("affix") or prior.get("affix_quality") != fresh.get("affix_quality")):
        return
    run = Expedition(core.db, core.run, joined=True)
    # Compare the entire stored loadout, including spell order and all costs.
    twins = core.db.execute("""SELECT b.instance FROM weapons a JOIN weapons b
        ON a.run=b.run AND a.holder=b.holder AND a.definition=b.definition
        AND a.quality=b.quality AND a.skill IS b.skill AND a.spells=b.spells AND a.affix=b.affix
        WHERE a.run=? AND a.instance=? AND a.holder=?""", (core.run, new, user))
    if {row[0] for row in twins} != {old, new}:
        return
    moved = core.db.execute("""UPDATE personal_growth SET instance=?
        WHERE run=? AND instance=? AND player=? AND stacks>0 AND NOT EXISTS
        (SELECT 1 FROM personal_growth WHERE run=? AND instance=? AND player=?)""",
        (new, core.run, old, user, core.run, new, user))
    if moved.rowcount != 1:
        return
    # One equipment snapshot may close several gaps. Deduplicate per item.
    run.drop(user, old, event["id"] + ":local-return:" + old)
    fresh["growth_floor"] = prior.pop("growth_floor", {})
    fresh.setdefault("baseline_floors", {})[user] = dict(fresh["growth_floor"])
    fresh["growth"] = run.held_stacks(user, new)
    fresh["pickup_base_growth"] = fresh["growth"]
    fresh["local_return_from"] = old
    prior.update(growth=0, owner=None, dropped_by=user)
    player["residuals"].pop(old, None)
    return True
