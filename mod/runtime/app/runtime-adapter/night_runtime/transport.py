"""Authenticated, bounded same-build transport with pinned team authority.

No automatic election: losing the authority pauses shared events. Native lobby
membership/packet integration remains unavailable until a verified host binds it.
TCP is an executable development transport and is never claimed as game tested.
"""
import hashlib
import hmac
import json
import socket
import struct

from . import REVISION
from .protocol import Rejected, canonical

MAX_FRAME = 1024 * 1024


def _exact(sock, size):
    chunks = bytearray()
    while len(chunks) < size:
        part = sock.recv(size - len(chunks))
        if not part:
            raise ConnectionError("transport_closed_mid_frame")
        chunks.extend(part)
    return bytes(chunks)


def send_frame(sock, message, secret):
    if len(secret) < 32:
        raise Rejected("transport_session_key_too_short")
    body = canonical(message).encode("utf-8")
    if len(body) > MAX_FRAME:
        raise Rejected("transport_frame_too_large")
    tag = hmac.digest(secret, body, "sha256")
    sock.sendall(struct.pack("!I", len(body)) + tag + body)


def receive_frame(sock, secret):
    if len(secret) < 32:
        raise Rejected("transport_session_key_too_short")
    length = struct.unpack("!I", _exact(sock, 4))[0]
    if not 0 < length <= MAX_FRAME:
        raise Rejected("transport_frame_length_invalid")
    tag, body = _exact(sock, 32), _exact(sock, length)
    if not hmac.compare_digest(tag, hmac.digest(secret, body, "sha256")):
        raise Rejected("transport_authentication_failed")
    result = json.loads(body)
    canonical(result)
    return result


def receive_peer_frame(sock, peer_secrets):
    """Read the existing frame once and identify its authenticated peer key."""
    if not peer_secrets or any(not isinstance(k,bytes) or len(k)<32 for k in peer_secrets.values()):
        raise Rejected('transport_session_key_too_short')
    length=struct.unpack('!I',_exact(sock,4))[0]
    if not 0<length<=MAX_FRAME:raise Rejected('transport_frame_length_invalid')
    tag,body=_exact(sock,32),_exact(sock,length)
    matches=[peer for peer,key in peer_secrets.items() if hmac.compare_digest(tag,hmac.digest(key,body,'sha256'))]
    if len(matches)!=1:raise Rejected('transport_peer_authentication_failed')
    value=json.loads(body);canonical(value)
    return matches[0],value


def exchange(address, message, secret, timeout=3):
    with socket.create_connection(address, timeout=timeout) as sock:
        send_frame(sock, message, secret)
        return receive_frame(sock, secret)


class TeamTransport:
    def __init__(self, store, *, run, team, local_peer, authority_peer, build, profile, term=1):
        if not all(isinstance(x, str) and x for x in (run, team, local_peer, authority_peer, build)):
            raise Rejected("verified_team_identity_required")
        if profile not in ("vanilla", "arms-anew-moreweapons") or type(term) is not int or term < 1:
            raise Rejected("transport_profile_or_term_invalid")
        self.store, self.run, self.team = store, run, team
        self.peer, self.authority, self.build, self.profile, self.term = local_peer, authority_peer, build, profile, term
        self.store.db.executescript("""
          CREATE TABLE IF NOT EXISTS transport_result(run TEXT, source TEXT, sequence INTEGER, result TEXT,
            PRIMARY KEY(run,source,sequence));
          CREATE TABLE IF NOT EXISTS outbox(run TEXT, source TEXT, sequence INTEGER, body TEXT, response TEXT,
            PRIMARY KEY(run,source,sequence));
        """)
        row = store.db.execute("SELECT * FROM authority WHERE run=?", (run,)).fetchone()
        binding = (team, authority_peer, term, build + ":" + profile)
        if row and (row["team"], row["peer"], row["term"], row["build"]) != binding:
            raise Rejected("authority_changed_requires_coordinator_rebind")
        if not row:
            store.db.execute("INSERT INTO authority VALUES(?,?,?,?,?)", (run, *binding))

    def enqueue(self, kind, message, *, target=None, time_ms=0):
        target = target or self.peer
        if kind not in ("event", "intent", "ack", "observation"):
            raise Rejected("unknown_transport_kind")
        if kind in ("event", "intent") and self.peer != self.authority:
            raise Rejected("only_authority_emits_canonical_events_or_intents")
        stream = self.peer + "=>" + target
        with self.store.transaction():
            if message.get("id"):
                for prior in self.store.db.execute("SELECT body FROM outbox WHERE run=? AND source=?", (self.run,stream)):
                    old=json.loads(prior[0])
                    if old["kind"]==kind and old["message"].get("id")==message["id"]:
                        if canonical(old["message"])!=canonical(message):raise Rejected("outbox_message_id_collision")
                        return old
            row = self.store.db.execute("SELECT COALESCE(MAX(sequence),0) FROM outbox WHERE run=? AND source=?", (self.run, stream)).fetchone()
            sequence = row[0] + 1
            envelope = {"v": 1, "revision": REVISION, "run": self.run, "team": self.team, "profile": self.profile,
                        "build": self.build, "source": self.peer, "authority": self.authority, "term": self.term,
                        "sequence": sequence, "target":target,"sent_time_ms":time_ms,"kind": kind, "message": message}
            self.store.db.execute("INSERT INTO outbox VALUES(?,?,?,?,NULL)", (self.run, stream, sequence, canonical(envelope)))
        return envelope

    def pending(self):
        return [json.loads(row[0]) for row in self.store.db.execute("SELECT body FROM outbox WHERE run=? AND source LIKE ? AND response IS NULL ORDER BY sequence", (self.run, self.peer+"=>%"))]

    def delivered(self, sequence, response, *, target=None):
        self.store.db.execute("UPDATE outbox SET response=? WHERE run=? AND source=? AND sequence=?", (canonical(response), self.run, self.peer+"=>"+(target or self.peer), sequence))

    def accept(self, envelope, handler):
        for key, expected in (("v", 1), ("revision", REVISION), ("run", self.run), ("team", self.team),
                              ("build", self.build), ("profile", self.profile), ("authority", self.authority), ("term", self.term), ("target",self.peer)):
            if envelope.get(key) != expected:
                raise Rejected("transport_" + key + "_mismatch")
        source, sequence = envelope.get("source"), envelope.get("sequence")
        if not isinstance(source, str) or type(sequence) is not int or sequence < 1:
            raise Rejected("transport_source_or_sequence_invalid")
        kind, message = envelope.get("kind"), envelope.get("message")
        if kind not in ("event", "intent", "ack", "observation") or not isinstance(message, dict):
            raise Rejected("transport_message_invalid")
        if kind in ("event", "intent") and source != self.authority:
            raise Rejected("non_authority_canonical_message")
        if message.get("run", self.run) != self.run or message.get("team", self.team) != self.team:
            raise Rejected("transport_inner_identity_mismatch")
        body = canonical(envelope)
        old = self.store.db.execute("SELECT body FROM inbox WHERE run=? AND source=? AND sequence=?", (self.run, source, sequence)).fetchone()
        if old:
            if old[0] != body:
                raise Rejected("transport_sequence_payload_collision")
            result = self.store.db.execute("SELECT result FROM transport_result WHERE run=? AND source=? AND sequence=?", (self.run, source, sequence)).fetchone()
            # Handler persists decisions/receipts itself. If the process died
            # before the reply was journaled, replaying the exact ID is safe.
            if result:
                return json.loads(result[0])
        else:
            unfinished=self.store.db.execute("SELECT 1 FROM inbox i LEFT JOIN transport_result r ON i.run=r.run AND i.source=r.source AND i.sequence=r.sequence WHERE i.run=? AND i.source=? AND r.result IS NULL LIMIT 1",(self.run,source)).fetchone()
            if unfinished:raise Rejected("transport_previous_delivery_requires_recovery")
            last = self.store.db.execute("SELECT sequence,time_ms FROM stream WHERE run=? AND source=?", (self.run, source)).fetchone()
            if sequence != (last["sequence"] + 1 if last else 1):
                raise Rejected("transport_sequence_gap_resend_required")
            stamp = message.get("time_ms", last["time_ms"] if last else 0)
            if type(stamp) is not int or (last and stamp < last["time_ms"]):
                raise Rejected("transport_monotonic_time_reversed")
            with self.store.transaction():
                self.store.db.execute("INSERT INTO inbox VALUES(?,?,?,?,?)", (self.run, source, sequence, str(message.get("id", source + ":" + str(sequence))), body))
                self.store.db.execute("INSERT OR REPLACE INTO stream VALUES(?,?,?,?)", (self.run, source, sequence, stamp))
        result = handler(kind, message)
        self.store.db.execute("INSERT OR REPLACE INTO transport_result VALUES(?,?,?,?)", (self.run, source, sequence, canonical(result)))
        return result


def serve_one(listener, secret, transport, handler):
    """One bounded exchange; caller owns lifetime, peer allowlist and shutdown."""
    connection, _address = listener.accept()
    with connection:
        connection.settimeout(3)
        result = transport.accept(receive_frame(connection, secret), handler)
        send_frame(connection, result, secret)
        return result
