"""Recover Growth requests for one actor. The bridge still owns write safety."""
import json

from .backend import Stale, Unavailable


ATTACHMENT_RETRY = ("verified_native_item_owner_binding_unavailable",
                    "native_attachment_readback_pending", "native_phase_preflight_stale")

# Keep unversioned and prepared requests even if no source head exists yet.
# The partial growth_resume index covers just this journal subset.
RESUME_SQL = """SELECT i.body,json_extract(i.ack,'$.reason') FROM intents i
    WHERE (i.state!='complete' OR json_extract(i.ack,'$.status')='unsupported')
    AND json_extract(i.body,'$.run')=? AND json_extract(i.body,'$.player')=?
    AND NOT EXISTS (SELECT 1 FROM source_heads h WHERE h.run=? AND h.player=?
        AND h.source=json_extract(i.body,'$.source_key')
        AND h.revision>json_extract(i.body,'$.expected.source_revision'))
    ORDER BY i.rowid"""


def candidates(db, scope, *, only_bound=False, only_removals=False):
    # Materialize before dispatch changes the journal. Periodic passes use only
    # current heads and cannot replay resource deltas or other one-shot actions.
    if only_removals:
        return pending_effects(db, *scope, removals_only=True)
    if not only_bound:
        return db.execute(RESUME_SQL, scope + scope).fetchall()
    rows = db.execute("""SELECT i.body,json_extract(i.ack,'$.reason')
        FROM source_heads h JOIN intents i ON i.id=h.intent
        WHERE h.run=? AND h.player=? AND h.source LIKE 'attachment:%'
        AND ((i.state='complete' AND json_extract(i.ack,'$.status')='unsupported'
        AND json_extract(i.ack,'$.reason') IN (?,?))
        OR (i.state='uncertain' AND json_extract(i.ack,'$.reason')=?))""",
        (*scope, *ATTACHMENT_RETRY)).fetchall()
    rows.extend(pending_effects(db, *scope, removals_only=False))
    return rows


def resume(runtime, now_ms, *, only_bound=False, only_removals=False):
    from trial_rules import EQUIPMENT_TRANSIENT
    scope = runtime.backend.scope
    binding = runtime.backend.bindings.get(scope, {})
    rows = candidates(runtime.store.db, scope, only_bound=only_bound, only_removals=only_removals)
    acks = []
    for body, reason in rows:
        intent = json.loads(body)
        kind = intent["kind"]
        if kind == "attachment.replace":
            if reason in ATTACHMENT_RETRY:
                item = binding.get("items", {}).get(intent["item"])
                if not item or any(item.get(k) != intent["expected"][k]
                                   for k in ("item_revision", "actor_epoch")):
                    continue
        elif reason in EQUIPMENT_TRANSIENT:
            if kind == "effect.remove" and not check_removal(runtime, intent, now_ms, reason):
                continue
            if kind == "effect.upsert" and not runtime.rules.equipment_retry_ready(runtime.backend, intent):
                continue
        elif only_bound or only_removals:
            continue
        ack = runtime.bridge.dispatch(intent, now_ms=now_ms)
        acks.append(ack)
        applied = ack["status"] in ("applied", "already_applied")
        if applied and kind == "effect.remove":
            confirmed(runtime, intent, now_ms)
        if not runtime.bridge.has_confirmed_receipt(intent) or applied:
            runtime.rules.acknowledge(ack)
    return acks


def pending_effects(db, run, player, *, removals_only):
    return db.execute("""SELECT i.body,json_extract(i.ack,'$.reason')
        FROM source_heads h JOIN intents i ON i.id=h.intent
        WHERE h.run=? AND h.player=? AND i.state='complete'
        AND json_extract(i.ack,'$.status')='unsupported'
        AND (json_extract(i.body,'$.kind')='effect.remove'
             OR (? AND json_extract(i.body,'$.kind')='effect.upsert'))
        ORDER BY h.revision""", (run, player, not removals_only)).fetchall()


def presence(backend, intent):
    snapshot = backend.snapshot or {}
    if (not backend.semantic_admitted or not backend.fresh()
            or backend.scope != (intent["run"], intent["player"])
            or snapshot.get("actor", {}).get("epoch") != intent["expected"]["actor_epoch"]):
        return "unavailable"
    effects = snapshot.get("active_effects")
    if not isinstance(effects, list):
        return "unavailable"
    try:
        for row in effects:
            if backend.logical_source(row["source_key"], *backend.scope) == intent["source_key"]:
                resource = backend._resource(intent["source_key"])
                if resource and row["native_id"] == resource["template_ids"][0]:
                    return "present"
                return "unavailable"
    except (Unavailable, Stale, KeyError, IndexError, TypeError, ValueError):
        return "unavailable"
    return "absent"


def record(runtime, intent, now, age, status, **detail):
    log = getattr(runtime.bridge, "playtest_log", None)
    if log:
        log.write(dict(kind="effect_cleanup", run_ms=now, elapsed_ms=age,
                       revision=intent["expected"]["source_revision"],
                       source=intent["source_key"], status=status, **detail))


def check_removal(runtime, intent, now, reason):
    # Only the current head can reach dispatch. Timers never authorize a write.
    ready = runtime.rules.equipment_retry_ready(runtime.backend, intent)
    if not hasattr(runtime, "_cleanup_timers"):
        runtime._cleanup_timers = {}
    timers = runtime._cleanup_timers
    key = intent["source_key"]
    item = timers.get(key)
    if not item or item["id"] != intent["id"]:
        item = timers[key] = dict(id=intent["id"], start=now, last=None)
        record(runtime, intent, now, 0, "pending", reason=reason)
    age = now - item["start"]
    if age >= 5000:
        observed = presence(runtime.backend, intent)
        if item["last"] != (observed, ready):
            record(runtime, intent, now, age, "overdue", observed=observed, ready=ready)
            item["last"] = (observed, ready)
    # Also ask the native remove operation to verify an already absent source.
    # Never infer a successful removal from an empty or missing snapshot.
    return ready


def confirmed(runtime, intent, now):
    item = getattr(runtime, "_cleanup_timers", {}).pop(intent["source_key"], None)
    if item and item["id"] == intent["id"]:
        record(runtime, intent, now, now - item["start"], "confirmed")
