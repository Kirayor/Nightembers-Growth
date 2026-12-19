"""Domain identities from verified creation/session tokens, never pointer guesses."""
import json
import uuid

from .protocol import Rejected, canonical


class Identities:
    def __init__(self, store):
        self.store = store
        self.bindings = {}  # ephemeral: (process generation, scene epoch, handle) -> domain ID
        self.process = None
        self.scene = None

    def stable(self, kind, run, token, *, evidence, domain_id=None):
        if evidence not in ("verified_hook", "replay") or not isinstance(token, str) or not token:
            raise Rejected("durable_identity_evidence_unavailable")
        if kind not in ("run", "player", "team", "item"):
            raise Rejected("identity_kind")
        # Native handle/address/definition identifiers are explicitly disallowed token kinds.
        prefixes = {"run": ("session:",), "player": ("account:",), "team": ("party:",), "item": ("creation:", "transfer:")}
        if not token.startswith(prefixes[kind]):
            raise Rejected("non_durable_token")
        if domain_id is not None:
            try:
                if not domain_id.startswith(kind + ":"):
                    raise ValueError()
                uuid.UUID(domain_id[len(kind)+1:])
            except (AttributeError, ValueError):
                raise Rejected("invalid_authoritative_domain_id") from None
        row = self.store.db.execute("SELECT id FROM identity WHERE kind=? AND run=? AND token=?", (kind, run, token)).fetchone()
        if not row and kind=="item":
            row=self.store.db.execute("SELECT item FROM item_token_alias WHERE run=? AND token=?",(run,token)).fetchone()
        if row:
            if domain_id is not None and row[0] != domain_id:
                raise Rejected("authoritative_identity_conflict")
            return row[0]
        if kind=="item" and token.startswith("transfer:"):
            raise Rejected("transfer_token_requires_verified_existing_lineage")
        value = domain_id or kind + ":" + str(uuid.uuid4())
        self.store.db.execute("INSERT INTO identity VALUES(?,?,?,?,?)", (kind, run, token, value, "{}"))
        return value

    def item_id(self,run,token):
        row=self.store.db.execute("SELECT id FROM identity WHERE kind='item' AND run=? AND token=?",(run,token)).fetchone()
        if not row:row=self.store.db.execute("SELECT item FROM item_token_alias WHERE run=? AND token=?",(run,token)).fetchone()
        return row[0] if row else None

    def link_transfer_token(self,item,run,token,event,*,evidence):
        if evidence not in ("verified_hook","replay") or not isinstance(token,str) or not token.startswith("transfer:") or not isinstance(event,str) or not event:
            raise Rejected("transfer_lineage_evidence_unavailable")
        row=self.store.db.execute("SELECT run FROM identity WHERE kind='item' AND id=?",(item,)).fetchone()
        if not row or row[0]!=run:raise Rejected("transfer_lineage_run_mismatch")
        previous=self.item_id(run,token)
        if previous and previous!=item:raise Rejected("transfer_token_lineage_collision")
        self.store.db.execute("INSERT OR IGNORE INTO item_token_alias VALUES(?,?,?,?)",(run,token,item,event))

    def unbind_item(self,item):
        self.bindings={key:value for key,value in self.bindings.items() if value['item']!=item}

    def link_transfer_creation(self,item,run,creation_token,transfer_token,event,*,evidence):
        if evidence not in ('verified_hook','replay') or not isinstance(creation_token,str)or not creation_token.startswith('creation:native:'):
            raise Rejected('native_transfer_creation_evidence_unavailable')
        if not isinstance(transfer_token,str)or not transfer_token.startswith('transfer:native:')or not isinstance(event,str)or not event:
            raise Rejected('native_transfer_creation_scope_unavailable')
        if self.item_id(run,transfer_token)!=item:raise Rejected('native_transfer_alias_missing')
        prior=self.item_id(run,creation_token)
        if prior and prior!=item:raise Rejected('native_transfer_creation_collision')
        self.store.db.execute('INSERT OR IGNORE INTO item_token_alias VALUES(?,?,?,?)',(run,creation_token,item,event))

    def native_key(self,item):
        """Journal-assigned wire key for a known domain item, not a game handle."""
        self.item(item)
        with self.store.transaction():
            key='domain-item-key:'+item;row=self.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
            if row:return int(row[0])
            counter='domain-item-key-counter';row=self.store.db.execute('SELECT body FROM meta WHERE key=?',(counter,)).fetchone()
            value=int(row[0])+1 if row else 1
            if value>=2**63:raise Rejected('native_domain_key_capacity')
            self.store.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(counter,str(value)))
            self.store.db.execute('INSERT INTO meta VALUES(?,?)',(key,str(value)))
            return value

    def transition(self, process, scene):
        if (process, scene) != (self.process, self.scene):
            self.bindings.clear()
            self.process, self.scene = process, scene

    def bind(self, item, *, handle, address, actor_epoch):
        self.item(item)  # must already have verified durable token
        if self.process is None or self.scene is None:
            raise Rejected("no_process_epoch")
        key = (self.process, self.scene, handle)
        previous = self.bindings.get(key)
        if previous and previous["item"] != item:
            raise Rejected("handle_reused_without_invalidation")
        self.bindings[key] = dict(item=item, address=address, actor_epoch=actor_epoch)

    def resolve(self, handle):
        return self.bindings.get((self.process, self.scene, handle))

    def item(self, item):
        row = self.store.db.execute("SELECT * FROM identity WHERE kind='item' AND id=?", (item,)).fetchone()
        if not row:
            raise Rejected("unknown_durable_item")
        return json.loads(row["data"])

    def update_item(self, item, *, owner, definition, quality, expected_revision=None):
        data = self.item(item)
        revision = data.get("revision", 0)
        if expected_revision is not None and revision != expected_revision:
            raise Rejected("item_revision_changed")
        data.update(owner=owner, definition=definition, quality=quality, revision=revision + 1)
        self.store.db.execute("UPDATE identity SET data=? WHERE id=?", (canonical(data), item))
        return data

    def transfer(self, item, from_player, to_player, expected_revision):
        data = self.item(item)
        if data.get("owner") != from_player:
            raise Rejected("transfer_owner_changed")
        # Identity and B's persisted draw remain intact; only ownership revision changes.
        return self.update_item(item, owner=to_player, definition=data["definition"], quality=data["quality"], expected_revision=expected_revision)

    def selected(self, handle, actor_epoch):
        binding = self.resolve(handle)
        if binding is None or binding["actor_epoch"] != actor_epoch:
            return {"item": None, "reason": "selected_equipment_identity_unverified"}
        data = self.item(binding["item"])
        if data.get("owner") is None:return {"item":None,"reason":"selected_item_has_no_verified_owner"}
        return {"item": binding["item"], "reason": None, **data}
