"""Durable bridge journal: decisions before effects; uncertain writes never retry."""
import contextlib
import json
import sqlite3

from .protocol import Rejected, canonical


class Store:
    def __init__(self, path=":memory:"):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS identity(kind TEXT, run TEXT, token TEXT, id TEXT UNIQUE,
            data TEXT, PRIMARY KEY(kind,run,token));
          CREATE TABLE IF NOT EXISTS item_token_alias(run TEXT,token TEXT,item TEXT REFERENCES identity(id),event TEXT,
            PRIMARY KEY(run,token));
          CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, body TEXT, state TEXT, result TEXT);
          CREATE TABLE IF NOT EXISTS intents(id TEXT PRIMARY KEY, body TEXT, state TEXT, ack TEXT);
          CREATE INDEX IF NOT EXISTS growth_pending ON intents(state)
            WHERE state!='complete';
          CREATE INDEX IF NOT EXISTS growth_resume ON intents(
            json_extract(body,'$.run'),json_extract(body,'$.player'))
            WHERE state!='complete' OR json_extract(ack,'$.status')='unsupported';
          CREATE TABLE IF NOT EXISTS authority(run TEXT PRIMARY KEY, team TEXT, peer TEXT, term INTEGER, build TEXT);
          CREATE TABLE IF NOT EXISTS inbox(run TEXT, source TEXT, sequence INTEGER, id TEXT, body TEXT,
            PRIMARY KEY(run,source,sequence), UNIQUE(run,id));
          CREATE TABLE IF NOT EXISTS stream(run TEXT, source TEXT, sequence INTEGER, time_ms INTEGER,
            PRIMARY KEY(run,source));
          CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, body TEXT);
          CREATE TABLE IF NOT EXISTS source_heads(run TEXT,player TEXT,source TEXT,revision INTEGER,intent TEXT,
            PRIMARY KEY(run,player,source));
          CREATE TABLE IF NOT EXISTS authority_scopes(run TEXT,player TEXT,revision INTEGER,body TEXT,
            PRIMARY KEY(run,player));
        """)

    @contextlib.contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        else:
            try:
                self.db.execute("COMMIT")
            except BaseException:
                try:
                    self.db.execute("ROLLBACK")
                except BaseException:
                    pass
                raise

    def put_message(self, table, message):
        if table not in ("events", "intents"):
            raise ValueError(table)
        body = canonical(message)
        inserted = self.db.execute(f"INSERT OR IGNORE INTO {table}(id,body,state) VALUES(?,?,?)", (message["id"], body, "prepared"))
        if inserted.rowcount:
            return None
        row = self.db.execute(f"SELECT * FROM {table} WHERE id=?", (message["id"],)).fetchone()
        if row:
            if row["body"] != body:
                raise Rejected("message_id_payload_collision")
            return dict(row)
        raise Rejected("message_journal_changed")

    def claim_intent(self, intent_id):
        result = self.db.execute("UPDATE intents SET state='applying' WHERE id=? AND (state='prepared' OR (state='complete' AND json_extract(ack,'$.status')='unsupported'))", (intent_id,))
        return bool(result.rowcount)

    def pending(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM intents WHERE rowid IN (SELECT rowid FROM intents WHERE state!='complete') ORDER BY rowid")]

    def close(self):
        self.db.close()

