"""Bounded read-only locator, isolated from the package12 parameter writer.

Header +8/+12 is observed item layout. The returned handle is ephemeral; this
module cannot prove ownership, quality, creation identity, pickup or transfer.
"""
import re
import struct
from pathlib import Path

PATTERN=rb'\x8b\x03\x89\x44\x24\x40\x48\x8b\x0d....\x48\x85\xc9'


def locate_image(path):
 data=Path(path).read_bytes()
 if len(data)<0x100 or data[:2]!=b'MZ':raise ValueError('Not a PE image')
 pe=struct.unpack_from('<I',data,0x3c)[0]
 if pe+24+64>len(data) or data[pe:pe+4]!=b'PE\0\0' or struct.unpack_from('<H',data,pe+4)[0]!=0x8664:raise ValueError('Expected AMD64 PE image')
 section=pe+24+struct.unpack_from('<H',data,pe+20)[0];hits=[]
 for i in range(struct.unpack_from('<H',data,pe+6)[0]):
  off=section+40*i
  if off+40>len(data):raise ValueError('Truncated section header')
  if data[off:off+8].rstrip(b'\0')!=b'.text':continue
  rva,size,raw=struct.unpack_from('<III',data,off+12)
  if raw+size>len(data):raise ValueError('Truncated text section')
  for match in re.finditer(PATTERN,data[raw:raw+size],re.S):
   ins=rva+match.start();disp=struct.unpack_from('<i',match.group(),9)[0]
   hits.append(dict(instruction_rva=ins,pointer_rva=ins+13+disp,instruction_hex=match.group().hex()))
 if len(hits)!=1:raise ValueError(f'Item locator is not unique: {len(hits)}')
 return dict(hits[0],image_size=struct.unpack_from('<I',data,pe+24+56)[0],pe_timestamp=struct.unpack_from('<I',data,pe+8)[0])


def item_records(memory,manager,skipped=None):
 pointers=memory.read(manager+8,4096*8);result=[]
 for slot in range(4096):
  address=struct.unpack_from('<Q',pointers,slot*8)[0]
  if not 0x10000<=address<0x0000800000000000 or address%8:continue
  try:
   raw=memory.read(address,16);handle,definition=struct.unpack_from('<II',raw,8)
   if handle&0xf0000000==0x80000000 and handle&0xffff==slot:
    if raw!=memory.read(address,16):
     if skipped is not None:skipped.append(dict(slot=slot,reason='unstable_header'))
     continue
    result.append(dict(slot=slot,address=address,handle=handle,definition=definition))
  except OSError:
   if skipped is not None:skipped.append(dict(slot=slot,reason='unreadable_header'))
 return result
