"""Read-only candidate weapon cache layout derived from the current executable.

This is the item's derived list, not proof that an effect is active on the actor.
Offsets are restricted to the observed class and checked executable entry bytes.
"""
import struct

VTABLE_RVA = 0x2C32488
REFRESH_RVA = 0x6A2E10
REFRESH_PREFIX = bytes.fromhex('40555357488d6c24b94881ec90000000')
RECORD_SIZE = 0x108
CAPACITY = 18


def decode(raw):
    if len(raw) != RECORD_SIZE:
        raise ValueError('Incomplete weapon cache record')
    first, second = raw[0xF0:0xF2]
    if first > CAPACITY or second > CAPACITY:
        raise ValueError('Weapon cache count exceeds observed capacity')
    return dict(
        attach_slots=list(struct.unpack_from('<3i',raw,0x20)),
        list_a=list(struct.unpack_from(f'<{first}i',raw,0x60)),
        list_b=list(struct.unpack_from(f'<{second}i',raw,0xA8)),
        list_a_flags=list(raw[0xF2:0xF2+first]),
        actor_effects_verified=False,
    )


def read_cache(memory,base,record,header):
    if struct.unpack_from('<Q',header)[0] != base + VTABLE_RVA:
        return dict(status='unsupported_item_class')
    if memory.read(base+REFRESH_RVA,len(REFRESH_PREFIX)) != REFRESH_PREFIX:
        return dict(status='executable_layout_mismatch')
    raw=memory.read(record['address'],RECORD_SIZE)
    if raw[:len(header)] != header or raw != memory.read(record['address'],RECORD_SIZE):
        return dict(status='unstable')
    try:
        decoded=decode(raw)
    except ValueError as exc:
        return dict(status='invalid_cache',reason=str(exc))
    return dict(status='captured',**decoded)


def compare_cache(before,after):
    """Compare observed lists without treating them as actor activation evidence."""
    if not before or not after:
        return dict(comparable=False,reason='not_captured')
    if before.get('status')!='captured' or after.get('status')!='captured':
        return dict(comparable=False,reason='cache_unavailable',
                    before_status=before.get('status'),after_status=after.get('status'))
    changes={key:dict(before=before[key],after=after[key])
             for key in ('attach_slots','list_a','list_b','list_a_flags')
             if before[key]!=after[key]}
    return dict(comparable=True,changed=bool(changes),changes=changes,
                actor_effects_verified=False)
