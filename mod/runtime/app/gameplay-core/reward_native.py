"""Persistent reward-to-NRMA adapter over Nightembers' existing named pipe.

The caller supplies the current process identity, verified eligibility and native
goods manifest. This module neither guesses discovery nor installs native hooks.
"""
import ctypes as c
import json
import secrets
import struct

class NativeRewardRejected(RuntimeError):
    """A valid native refusal for one command, not a broken transport/ABI."""


class Request(c.LittleEndianStructure):
    _fields_ = [('abi', c.c_uint32), ('kind', c.c_uint32), ('scope', c.c_uint64),
                ('ticket', c.c_uint64), ('ball', c.c_uint64), ('revision', c.c_uint32),
                ('slot', c.c_uint32), ('goods', c.c_uint32*3), ('tiers', c.c_uint32*3),
                ('refresh_mask', c.c_uint32), ('map', c.c_uint32),
                ('position', c.c_float*3), ('reserved', c.c_uint32)]


class Reply(c.LittleEndianStructure):
    _fields_ = [('abi', c.c_uint32), ('status', c.c_uint32), ('ticket', c.c_uint64),
                ('ball', c.c_uint64), ('revision', c.c_uint32), ('handles', c.c_uint32*3)]


class Event(c.LittleEndianStructure):
    _fields_ = [('sequence', c.c_uint64), ('scope', c.c_uint64), ('ball', c.c_uint64),
                ('kind', c.c_uint32), ('slot', c.c_uint32), ('revision', c.c_uint32),
                ('good', c.c_uint32), ('level', c.c_int32), ('reserved', c.c_uint32)]

class Eligibility(c.LittleEndianStructure):
    _fields_ = [('abi', c.c_uint32), ('count', c.c_uint32), ('scope', c.c_uint64),
                ('sampled_ms', c.c_uint64), ('owners', c.c_int32*64)]


class RewardPipe:
    def __init__(self, native_pipe):
        self.pipe = native_pipe

    def submit(self, request):
        return struct.unpack('<I', self.pipe.call(54, bytes(request)))[0]

    def eligibility(self, scope):
        raw = self.pipe.call(57, struct.pack('<Q', scope))
        if len(raw) != 8+c.sizeof(Eligibility):
            raise ValueError('Reward eligibility ABI mismatch')
        status, reserved = struct.unpack_from('<II', raw)
        if reserved or status not in (0, 1):
            raise RuntimeError(f'Reward eligibility channel unavailable: {status}')
        if status == 0:
            return None
        value = Eligibility.from_buffer_copy(raw[8:])
        if value.abi != 1 or value.scope != scope or value.count > 64:
            raise ValueError('Invalid reward eligibility scope or ABI')
        owners = list(value.owners[:value.count])
        if any(n <= 0 for n in owners) or len(set(owners)) != len(owners):
            raise ValueError('Invalid reward eligibility source IDs')
        return owners

    def poll(self, scope, ticket):
        return Reply.from_buffer_copy(self.pipe.call(55, struct.pack('<QQ', scope, ticket)))

    def event(self, scope, after):
        raw = self.pipe.call(56, struct.pack('<QQ', scope, after))
        if len(raw) != 8+c.sizeof(Event):
            raise ValueError('Reward event ABI mismatch')
        status, reserved = struct.unpack_from('<II', raw)
        if reserved or status not in (0, 1):
            raise RuntimeError(f'Reward event channel unavailable: {status}')
        return Event.from_buffer_copy(raw[8:]) if status == 1 else None


class RewardNative:
    def __init__(self, service, transport, run, player, process_epoch, goods):
        self.service, self.db, self.transport = service, service.db, transport
        self.run, self.player, self.goods = run, player, goods
        if not isinstance(process_epoch, str) or not process_epoch:
            raise ValueError('Verified process epoch required')
        ids = [v['good'] for v in goods.values()]
        if set(goods) != set(service.entries) or len(set(ids)) != len(ids) or any(type(n) is not int or not 0 < n < 0x10000000 for n in ids):
            raise ValueError('One distinct native menu good per selected entry required')
        self.by_good = {v['good']: key for key, v in goods.items()}
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS core_reward_bridge_scopes (
              run TEXT, player TEXT, epoch TEXT, scope INTEGER UNIQUE, cursor INTEGER,
              PRIMARY KEY(run,player));
            CREATE TABLE IF NOT EXISTS core_reward_bridge_keys (
              number INTEGER PRIMARY KEY AUTOINCREMENT, scope INTEGER, kind TEXT, name TEXT,
              UNIQUE(scope,kind,name));
            CREATE TABLE IF NOT EXISTS core_reward_bridge_requests (
              scope INTEGER, ticket INTEGER, body BLOB, PRIMARY KEY(scope,ticket));
        ''')
        if 'closed' not in {r[1] for r in self.db.execute('PRAGMA table_info(core_reward_bridge_scopes)')}:
            self.db.execute('ALTER TABLE core_reward_bridge_scopes ADD COLUMN closed INTEGER NOT NULL DEFAULT 0')
        prior = self.db.execute('SELECT epoch,scope FROM core_reward_bridge_scopes WHERE run=? AND player=?', (run, player)).fetchone()
        if prior and prior[0] != process_epoch:
            raise ValueError('Cross-process continuation is not supported by this candidate')
        self.scope = prior[1] if prior else secrets.randbelow((1 << 63)-1)+1
        if not prior:
            self.db.execute('INSERT INTO core_reward_bridge_scopes(run,player,epoch,scope,cursor) VALUES(?,?,?,?,0)', (run, player, process_epoch, self.scope))
        self.db.commit()

    def _key(self, kind, name):
        self.db.execute('INSERT OR IGNORE INTO core_reward_bridge_keys(scope,kind,name) VALUES(?,?,?)', (self.scope, kind, name))
        result = self.db.execute('SELECT number FROM core_reward_bridge_keys WHERE scope=? AND kind=? AND name=?', (self.scope, kind, name)).fetchone()[0]
        self.db.commit()
        return result

    def _request(self, key, kind, payload):
        r = Request(abi=1, kind=kind, scope=self.scope, ticket=self._key('command', key))
        if 'ball' in payload:
            r.ball = self._key('ball', payload['ball'])
        r.revision = payload.get('revision', 0)
        r.slot = payload.get('slot') or 0
        if kind == 7:
            r.goods[0] = payload['effect']
        if kind == 8:
            equipment=payload['equipment']
            r.goods[:]=[equipment['lotId'],equipment['weaponId'],equipment['customId']]
            r.tiers[:]=payload.get('attachments',[0,0,0])
        if kind == 9:r.goods[:]=[payload['lot'],payload['good'],1]
        if kind == 10:r.goods[0]=payload['amount']
        if kind == 11:r.goods[0]=payload['lot']
        if kind == 13:r.ball=payload.get('nativeBall',0);r.revision=payload.get('nativeRevision',0)
        if kind == 14:r.ball=payload['target_ticket'];r.goods[:]=payload['handles']
        for i, entry in enumerate(payload.get('options', [])):
            if entry is not None:
                r.goods[i] = self.goods[entry]['good']
                r.tiers[i] = {'blue': 1, 'purple': 2, 'gold': 3}[self.service.entries[entry]['quality']]
        r.refresh_mask = sum(1 << i for i, used in enumerate(payload.get('refreshes', [])) if used)
        if kind == 5:
            pos = payload['position']
            if set(pos) != {'map', 'xyz'} or len(pos['xyz']) != 3:
                raise ValueError('Verified native map and world position required')
            r.map = pos['map']
            r.position[:] = pos['xyz']
        old = self.db.execute('SELECT body FROM core_reward_bridge_requests WHERE scope=? AND ticket=?', (self.scope, r.ticket)).fetchone()
        if old and old[0] != bytes(r):
            raise ValueError('Native command payload changed after preparation')
        self.db.execute('INSERT OR IGNORE INTO core_reward_bridge_requests VALUES(?,?,?)', (self.scope, r.ticket, bytes(r)))
        self.db.commit()
        return r

    def _send(self, request):
        status = self.transport.submit(request)
        if status in (3, 5, 6):
            raise NativeRewardRejected(f'Native reward request {request.ticket} stopped with status {status}')
        if status not in (0, 1):
            raise RuntimeError(f'Native reward request {request.ticket} stopped with status {status}')
        reply = self.transport.poll(request.scope, request.ticket)
        if reply.abi != 1 or reply.ticket != request.ticket:
            raise RuntimeError(f'Native reward receipt mismatch or failed: {reply.status}')
        if reply.status in (3, 5, 6):
            raise NativeRewardRejected(f'Native reward receipt {request.ticket} stopped with status {reply.status}')
        if reply.status not in (0, 1):
            raise RuntimeError(f'Unknown native reward status: {reply.status}')
        return reply

    def begin(self):
        return self._send(self._request('begin', 1, {})).status == 1

    def grant_passive(self, command, effect):
        request = self._request(command['id'], 7, dict(effect=effect))
        reply = self._send(request)
        if reply.status != 1:
            return None
        if reply.ball or reply.revision:
            raise ValueError('Passive receipt names a different command kind')
        game = json.loads(self.db.execute('SELECT state FROM core_runs WHERE run=?', (self.run,)).fetchone()[0])
        return dict(command=command['id'], applied=True, origin=game['origin'],
                    scope=self.scope, ticket=request.ticket)

    def equipment_drop(self,command,*,submit=True):
        equipment=command['payload']['equipment']
        if not submit:
            key=self.db.execute("SELECT number FROM core_reward_bridge_keys WHERE scope=? AND kind='command' AND name=?",(self.scope,command['id'])).fetchone()
            if not key or not self.db.execute('SELECT 1 FROM core_reward_bridge_requests WHERE scope=? AND ticket=?',(self.scope,key[0])).fetchone():return None
        request=self._request(command['id'],8,dict(equipment=equipment,attachments=command['payload'].get('attachments',[0,0,0])))
        reply=self._send(request)if submit else self.transport.poll(self.scope,request.ticket)
        if reply.status!=1:return None
        uid,weapon,custom=reply.handles
        if reply.abi!=1 or reply.ticket!=request.ticket or reply.ball or reply.revision or not uid or weapon!=equipment['weaponId'] or custom!=equipment['customId']:
            raise ValueError('Companion receipt differs from the frozen native equipment')
        return dict(scope=self.scope,ticket=request.ticket,uid=uid,weapon=weapon,custom=custom)

    def grant_equipment(self, command):
        drop=self.equipment_drop(command)
        if drop is None:return None
        uid,weapon,custom=drop['uid'],drop['weapon'],drop['custom']
        # The generation-bearing native ground UID identifies this exact drop;
        # never register a second item when reconciling the same command.
        item=f'reward-ground:{self.scope}:{uid}'
        latest=self.db.execute('SELECT MAX(time_ms) FROM core_events WHERE run=?',(self.run,)).fetchone()[0] or 0
        if 'attachments' in command['payload']:
            self.service.record_equipment_drop(self.run,self.player,command['id'],item)
        else:
            self.service.register_equipment(self.run,self.player,command['id'],item=item,
                definition=weapon,capabilities=[],time_ms=latest)
        game=json.loads(self.db.execute('SELECT state FROM core_runs WHERE run=?',(self.run,)).fetchone()[0])
        return dict(command=command['id'],applied=True,origin=game['origin'],scope=self.scope,
                    ticket=drop['ticket'],item=item,native_ground_uid=uid,custom_id=custom)

    def grant_instant(self,command):
        kind={'goods':9,'runes':10,'source-potential':11}[command['kind']]
        request=self._request(command['id'],kind,command['payload']);reply=self._send(request)
        if reply.status!=1:return None
        if reply.ball or reply.revision:raise ValueError('Instant receipt differs from its command kind')
        handles=list(reply.handles)
        if kind==9 and (not handles[0]or handles[1:]!=[10101,1]):raise ValueError('Stone ground receipt mismatch')
        if kind==10 and (handles[1]-handles[0]!=handles[2]or handles[1]!=min(999999999,handles[0]+command['payload']['amount'])):raise ValueError('Native rune balance receipt mismatch')
        if kind==11 and (not all(handles)or len(set(handles))!=3):raise ValueError('Source potential ground receipts mismatch')
        game=json.loads(self.db.execute('SELECT state FROM core_runs WHERE run=?',(self.run,)).fetchone()[0])
        return dict(command=command['id'],applied=True,origin=game['origin'],scope=self.scope,ticket=request.ticket,handles=handles)

    def pump(self, context):
        """One bounded helper tick. Unimplemented grant kinds remain pending."""
        if not self.begin():
            return
        # Commit ingress before progressing commands; the journal makes replay safe.
        cursor = self.db.execute('SELECT cursor FROM core_reward_bridge_scopes WHERE scope=?', (self.scope,)).fetchone()[0]
        event = self.transport.event(self.scope, cursor)
        if event is not None:
            if event.scope != self.scope or event.sequence <= cursor or event.reserved:
                raise ValueError('Native menu event does not belong to this scope')
            if event.kind in (4, 5):
                if event.ball or event.slot or event.revision or (event.kind == 4 and event.good) or not 2 <= event.level <= 20:
                    raise ValueError('Invalid native level observation')
                # kind 5 carries the native panel's integer discovery sampled
                # in the same game update; kind 4 explicitly has no value.
                self.service.record_level(self.run, self.player, event.level,
                                          event.good if event.kind == 5 else None, context)
            else:
                row = self.db.execute('SELECT name FROM core_reward_bridge_keys WHERE number=? AND scope=? AND kind=?', (event.ball, self.scope, 'ball')).fetchone()
                if not row or event.kind not in (1, 2, 3):
                    raise ValueError('Unknown native ball/event')
                body = dict(id=f'{self.scope}:{event.sequence}', ball=row[0], kind={1:'open',2:'refresh',3:'select'}[event.kind],
                            slot=event.slot, revision=event.revision, entry=self.by_good.get(event.good), level=event.level)
                self.service.native_menu_event(self.run, self.player, body, dict(context,nativeSelectionBall=event.ball,nativeSelectionRevision=event.revision))
            self.db.execute('UPDATE core_reward_bridge_scopes SET cursor=? WHERE scope=?', (event.sequence, self.scope))
            self.db.commit()
        blocked, waiting = [], set()
        for command in self.service.pending_commands(self.run, self.player):
            kind = {'spawn-orb':2, 'sync-orb':3, 'consume-orb':4, 'move-orb':5}.get(command['kind'])
            if kind is None:
                continue
            ball = command['payload']['ball']
            if ball in waiting:
                continue
            request = self._request(command['id'], kind, command['payload'])
            self.service.mark_dispatched(self.run, self.player, command['id'])
            try:
                reply = self._send(request)
            except NativeRewardRejected as error:
                waiting.add(ball)
                blocked.append(dict(ball=ball, command=command['id'], reason=str(error)))
                continue
            if reply.status != 1:
                waiting.add(ball)
                continue
            if reply.ball != request.ball or reply.revision != request.revision:
                raise ValueError('Native receipt names a different ball or revision')
            game = json.loads(self.db.execute('SELECT state FROM core_runs WHERE run=?', (self.run,)).fetchone()[0])
            receipt = dict(command=command['id'], applied=True, origin=game['origin'],
                           scope=self.scope, ticket=request.ticket, handles=list(reply.handles))
            self.service.acknowledge(self.run, self.player, command['id'], receipt)
        return dict(blocked=blocked, waiting=sorted(waiting))

    def finish(self):
        if self._send(self._request('end', 6, {})).status != 1:
            return False
        self.db.execute('UPDATE core_reward_bridge_scopes SET closed=1 WHERE scope=?', (self.scope,))
        self.db.commit()
        return True
