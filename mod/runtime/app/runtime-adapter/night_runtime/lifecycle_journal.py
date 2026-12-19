"""Read native-owned atomic boundary snapshots, never the game's save bytes."""
import ctypes
import os
import re
from pathlib import Path
from .backend import Unavailable
from .launch_origin import save_namespace
from .native_pipe import LaunchOrigin,LifecycleEvent,decode_redirector_origin


class Journal(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint32) for name in ('magic','abi','size','pending')]+[
        (name,ctypes.c_uint64) for name in ('process_started','epoch','last_sequence','steam_id','read_ms')]+[
        (name,ctypes.c_uint32) for name in ('source_lost','count')]+[('origin',LaunchOrigin),('events',LifecycleEvent*64)]


class JournalV2(ctypes.Structure):
    _fields_=Journal._fields_+[('redirector',ctypes.c_ubyte*2080)]


def _open_shared(path):
    if os.name!='nt':return path.open('rb')
    import msvcrt
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateFileW.argtypes=[ctypes.c_wchar_p,ctypes.c_uint32,ctypes.c_uint32,ctypes.c_void_p,ctypes.c_uint32,ctypes.c_uint32,ctypes.c_void_p]
    kernel.CreateFileW.restype=ctypes.c_void_p
    kernel.CloseHandle.argtypes=[ctypes.c_void_p];kernel.CloseHandle.restype=ctypes.c_int
    # Our read must not prevent the producer replacing the canonical file.
    handle=kernel.CreateFileW(str(path),0x80000000,1|2|4,None,3,0x80,None)
    if handle==ctypes.c_void_p(-1).value:raise ctypes.WinError(ctypes.get_last_error())
    try:fd=msvcrt.open_osfhandle(handle,os.O_RDONLY|os.O_BINARY)
    except BaseException:kernel.CloseHandle(handle);raise
    try:return os.fdopen(fd,'rb')
    except BaseException:os.close(fd);raise


def _candidate_exists(path):
    try:Path(str(path)+'.tmp').stat();return True
    except FileNotFoundError:return False


def _read_snapshot(path):
    def stamp(s):return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)
    try:
        with _open_shared(path) as stream:
            before=os.fstat(stream.fileno())
            if before.st_size not in (ctypes.sizeof(Journal),ctypes.sizeof(JournalV2)):raise Unavailable('native_lifecycle_journal_truncated')
            raw=stream.read(ctypes.sizeof(JournalV2)+1);after=os.fstat(stream.fileno())
            if stamp(before)!=stamp(after) or stamp(after)!=stamp(path.stat()):raise Unavailable('native_lifecycle_journal_changed')
    except OSError as exc:
        if _candidate_exists(path):raise Unavailable('native_lifecycle_journal_uncommitted_candidate') from None
        raise Unavailable('native_lifecycle_journal_read_failed:'+str(exc)) from None
    if len(raw) not in (ctypes.sizeof(Journal),ctypes.sizeof(JournalV2)):raise Unavailable('native_lifecycle_journal_truncated')
    return raw


def read_journals(origin,namespace,current,floor=None,*,fresh=False):
    directory=Path(origin['appdata'])/'Nightembers/lifecycle-v1'
    try:
        files=set(directory.glob('*.bin'))
        # A failed first replacement may leave ONLY a candidate, while a later
        # failure can leave a healthy-looking older canonical file beside it.
        files.update(p.with_suffix('') for p in directory.glob('*.bin.tmp'))
    except OSError as exc:raise Unavailable('native_lifecycle_journal_unavailable:'+str(exc)) from None
    result=[];found=False
    for path in sorted(files,key=lambda p:tuple(map(int,p.stem.split('-'))) if re.fullmatch(r'\d+-\d+',p.stem) else (0,0)):
        if not re.fullmatch(r'\d+-\d+',path.stem):raise Unavailable('native_lifecycle_journal_name_invalid')
        identity=tuple(map(int,path.stem.split('-')))
        if identity>current or floor and identity<tuple(floor):continue
        if fresh and identity!=current:continue
        raw=_read_snapshot(path)
        layout=JournalV2 if len(raw)==ctypes.sizeof(JournalV2) else Journal
        value=layout.from_buffer_copy(raw)
        if (value.magic,value.abi,value.size)!=(0x4e524a4c,2 if layout is JournalV2 else 1,ctypes.sizeof(layout)) or value.count>64 or value.count>value.last_sequence or (value.process_started,value.epoch)!=identity:
            raise Unavailable('native_lifecycle_journal_invalid')
        stored={name:getattr(value.origin,name) for name in ('status','process_started')}
        for name in ('self_module','appdata'):
            stored[name]=bytes(getattr(value.origin,name)).decode('utf-16-le').split('\0',1)[0]
        if value.origin.config_size>=16384:raise Unavailable('native_lifecycle_journal_origin_invalid')
        stored['config_text']=bytes(value.origin.config[:value.origin.config_size]).decode('utf-8-sig')
        if layout is JournalV2:stored['redirector']=decode_redirector_origin(bytes(value.redirector))
        ns=save_namespace(stored,value.process_started,value.steam_id)
        if (ns['account'],ns['save_namespace'])!=(namespace['account'],namespace['save_namespace']):continue
        if _candidate_exists(path):raise Unavailable('native_lifecycle_journal_uncommitted_candidate')
        if value.pending or value.source_lost:raise Unavailable('native_lifecycle_journal_incomplete_boundary')
        first=value.last_sequence-value.count+1;events=[]
        for event in value.events[:value.count]:
            row={k:getattr(event,k) for k,_ in LifecycleEvent._fields_}
            if row['sequence']!=first+len(events) or row['steam_id']!=value.steam_id or row['state']!=1 or row['reason']:
                raise Unavailable('native_lifecycle_journal_event_invalid')
            events.append(row)
        packet={'process_started':value.process_started,'epoch':value.epoch,'read_ms':value.read_ms,
                'steam_id':value.steam_id,'first_sequence':first,'last_sequence':value.last_sequence,'events':events}
        if identity==current:found=True
        result.append((packet,ns))
    if not found:raise Unavailable('native_lifecycle_current_journal_unavailable')
    return result
