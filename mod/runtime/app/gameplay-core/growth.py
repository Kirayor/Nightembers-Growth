"""Per-expedition weapon state. Inputs are resolved game events, not weapon names or slot numbers."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass
import json
import sqlite3


@dataclass(frozen=True)
class Affix:
    family: str
    kind: str
    costs: tuple[int, ...] = ()

    def encode(self):
        return json.dumps(asdict(self), separators=(",", ":"))

    @classmethod
    def decode(cls, value):
        obj = json.loads(value)
        return cls(obj["family"], obj["kind"], tuple(obj["costs"]))


@dataclass(frozen=True)
class Weapon:
    definition: int
    quality: int
    skill: int | None
    spells: tuple[int, ...]
    affix: Affix | None


class Expedition:
    """One run in a SQLite file. The caller owns the connection and the stable instance IDs."""

    def __init__(self, db: sqlite3.Connection, run: str, *, joined=False):
        self.db, self.run = db, run
        self.transaction = nullcontext() if joined else db
        if joined:
            if not db.in_transaction:
                raise RuntimeError("Expected the game event transaction")
        else:
            self.prepare(db)
        with self.transaction:
            db.execute("INSERT OR IGNORE INTO expeditions(run) VALUES (?)", (run,))

    @staticmethod
    def prepare(db):
        if db.in_transaction:
            raise RuntimeError("Prepare the schema before processing events")
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS expeditions (
                run TEXT PRIMARY KEY, closed INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS weapons (
                run TEXT NOT NULL REFERENCES expeditions(run), instance TEXT NOT NULL,
                definition INTEGER NOT NULL, quality INTEGER NOT NULL CHECK(quality BETWEEN 0 AND 3),
                skill INTEGER, spells TEXT NOT NULL, affix TEXT, holder TEXT,
                PRIMARY KEY(run, instance)
            );
            CREATE TABLE IF NOT EXISTS personal_growth (
                run TEXT NOT NULL, instance TEXT NOT NULL, player TEXT NOT NULL, stacks INTEGER NOT NULL,
                PRIMARY KEY(run, instance, player),
                FOREIGN KEY(run, instance) REFERENCES weapons(run, instance) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS ground_drops (
                run TEXT NOT NULL, ground TEXT NOT NULL, instance TEXT NOT NULL, payload BLOB NOT NULL,
                picked_by TEXT, PRIMARY KEY(run, ground),
                FOREIGN KEY(run, instance) REFERENCES weapons(run, instance) ON DELETE CASCADE
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_ground_location
                ON ground_drops(run, instance) WHERE picked_by IS NULL;
            CREATE TABLE IF NOT EXISTS receipts (
                run TEXT NOT NULL REFERENCES expeditions(run), player TEXT NOT NULL,
                kind TEXT NOT NULL, event TEXT NOT NULL, PRIMARY KEY(run, player, kind, event)
            );
        """)

    @contextmanager
    def _event(self, player, kind, event):
        # The receipt and its effects commit together. Event IDs are local to the reporting player.
        with self.transaction:
            inserted = self.db.execute("""
                INSERT INTO receipts(run, player, kind, event)
                SELECT run, ?, ?, ? FROM expeditions WHERE run=? AND closed=0
                ON CONFLICT DO NOTHING
            """, (player, kind, event, self.run))
            yield bool(inserted.rowcount)

    def observe_drop(self, instance: str, result: Weapon):
        """Register the rolled ground item once. A corpse supplies a new instance in this expedition."""
        with self.transaction:
            self._register(instance, result)

    def _register(self, instance, result):
        self.db.execute("""
            INSERT INTO weapons(run, instance, definition, quality, skill, spells, affix)
            SELECT run, ?, ?, ?, ?, ?, ? FROM expeditions WHERE run=? AND closed=0
            ON CONFLICT DO NOTHING
        """, (instance, result.definition, result.quality, result.skill, json.dumps(result.spells),
              result.affix.encode() if result.affix else None, self.run))

    def place_ground(self, ground: str, payload: bytes, result: Weapon, *,
                     instance: str | None = None, dropped_by: str | None = None):
        """Record one native placement. A later placement of the same weapon has a new ground key."""
        if dropped_by is not None and not instance:
            raise ValueError("A player drop requires the identity of their inventory item")
        instance = instance or "loot:" + ground
        with self.transaction:
            self._register(instance, result)
            prior = self.db.execute("SELECT instance, payload FROM ground_drops WHERE run=? AND ground=?",
                                    (self.run, ground)).fetchone()
            if prior:
                if tuple(prior) != (instance, payload):
                    raise ValueError("Conflicting placement for the same ground item")
                return instance
            if not self.db.execute("SELECT 1 FROM expeditions WHERE run=? AND closed=0", (self.run,)).fetchone():
                return None
            current = self.weapon(instance)
            if current != result:
                if result.quality <= current.quality or (current.skill, current.spells) != (result.skill, result.spells):
                    raise ValueError("Ground weapon differs from the registered weapon")
                self._upgrade(instance, current, result.definition, result.quality, result.affix)
            released = self.db.execute("""
                UPDATE weapons SET holder=NULL WHERE run=? AND instance=? AND (holder IS NULL OR holder=?)
            """, (self.run, instance, dropped_by))
            if not released.rowcount:
                raise ValueError("Drop does not belong to this holder")
            self.db.execute("INSERT INTO ground_drops(run,ground,instance,payload) VALUES(?,?,?,?)",
                            (self.run, ground, instance, payload))
        return instance

    def take_ground(self, ground: str, player: str, payload: bytes) -> str | None:
        with self.transaction:
            updated = self.db.execute("UPDATE ground_drops SET picked_by=? WHERE run=? AND ground=? AND picked_by IS NULL",
                                      (player, self.run, ground))
            row = self.db.execute("SELECT instance,payload,picked_by FROM ground_drops WHERE run=? AND ground=?",
                                  (self.run, ground)).fetchone()
            if row is None:
                return None
            instance, placed_payload, picked_by = row
            if payload != placed_payload:
                raise ValueError("Picked up payload differs from the placed item")
            if updated.rowcount:
                self.db.execute("UPDATE weapons SET holder=? WHERE run=? AND instance=?", (player, self.run, instance))
                return instance
            # Replayed pickups must never take the weapon back from its current owner.
            return instance if picked_by == player else None

    def pickup(self, player: str, instance: str, event: str):
        """An observed pickup establishes current ownership, including a pickup from a teammate."""
        with self._event(player, "pickup", event) as first:
            if first:
                updated = self.db.execute("UPDATE weapons SET holder=? WHERE run=? AND instance=?",
                                          (player, self.run, instance))
                if not updated.rowcount:
                    raise KeyError(instance)

    def drop(self, player: str, instance: str, event: str):
        with self._event(player, "drop", event) as first:
            if first:
                self.db.execute("UPDATE weapons SET holder=NULL WHERE run=? AND instance=? AND holder=?",
                                (self.run, instance, player))

    def credit(self, player: str, event: str, eligible_instances):
        """One resolved growth trigger; the caller supplies qualifying equipped instances."""
        with self._event(player, "growth", event) as first:
            if first:
                self.db.executemany("""
                    INSERT INTO personal_growth(run, instance, player, stacks)
                    SELECT run, instance, holder, 1 FROM weapons
                    WHERE run=? AND instance=? AND holder=? AND affix IS NOT NULL
                    ON CONFLICT(run, instance, player) DO UPDATE SET stacks=stacks+1
                """, ((self.run, instance, player) for instance in set(eligible_instances)))

    def reinforce(self, player: str, instance: str, event: str, *, definition: int,
                  quality: int, affix: Affix | None):
        """Apply a resolved upgrade. The shared weapon changes once; players' counters carry over."""
        with self._event(player, "upgrade", event) as first:
            if not first:
                return
            current = self.weapon(instance)
            if quality <= current.quality:
                return
            self._upgrade(instance, current, definition, quality, affix)

    def _upgrade(self, instance, current, definition, quality, affix):
        if (current.affix.family if current.affix else None) != (affix.family if affix else None):
            raise ValueError("Reinforcement changed the growth family")
        self.db.execute("UPDATE weapons SET definition=?, quality=?, affix=? WHERE run=? AND instance=?",
                        (definition, quality, affix.encode() if affix else None, self.run, instance))

    def weapon(self, instance: str) -> Weapon:
        row = self.db.execute("SELECT definition, quality, skill, spells, affix FROM weapons "
                              "WHERE run=? AND instance=?", (self.run, instance)).fetchone()
        if row is None:
            raise KeyError(instance)
        definition, quality, skill, spells, affix = row
        return Weapon(definition, quality, skill, tuple(json.loads(spells)), Affix.decode(affix) if affix else None)

    def held_stacks(self, player: str, instance: str) -> int | None:
        """Return the holder's count, including zero. None means this item supplies no growth to them."""
        row = self.db.execute("""
            SELECT COALESCE(g.stacks, 0) FROM weapons AS w
            LEFT JOIN personal_growth AS g ON g.run=w.run AND g.instance=w.instance AND g.player=w.holder
            WHERE w.run=? AND w.instance=? AND w.holder=? AND w.affix IS NOT NULL
        """, (self.run, instance, player)).fetchone()
        return row[0] if row else None

    def finish(self):
        with self.transaction:
            self.db.execute("UPDATE expeditions SET closed=1 WHERE run=?", (self.run,))
            self.db.execute("DELETE FROM weapons WHERE run=?", (self.run,))
            self.db.execute("DELETE FROM receipts WHERE run=?", (self.run,))
