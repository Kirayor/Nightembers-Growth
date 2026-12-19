"""One local helper for the lifetime of the ME3 game process."""
import os, sys, ctypes, threading, traceback
from pathlib import Path

def start():
    parent=int(sys.argv[1])
    mode='manager'
    if parent!=os.getppid():
        raise SystemExit('Invalid parent or mode')
    root=Path(__file__).resolve().parent
    os.chdir(root)
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.OpenProcess.restype=k.CreateMutexW.restype=ctypes.c_void_p
    k.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_uint32]
    handle=k.OpenProcess(0x100000,False,parent)
    if not handle: raise ctypes.WinError(ctypes.get_last_error())
    mutex=k.CreateMutexW(None,False,'Local\\NightembersGrowth-'+str(parent))
    if not mutex or ctypes.get_last_error()==183:raise SystemExit('Helper already running or mutex unavailable')
    state=root/'state'/mode
    state.mkdir(parents=True,exist_ok=True)
    sys.stdout=sys.stderr=(state/'helper.log').open('a',encoding='utf8',buffering=1)
    print((root.parent/'VERSION.txt').read_text().strip(),mode,parent)
    os.environ.update(NIGHTEMBERS_GROWTH_TRIAL_MODE='GrowthRelease',
        NIGHTEMBERS_INVITE_RESCUE='1',
        NIGHTEMBERS_EXPORT_DIAGNOSTICS='0')
    stop=threading.Event()
    def watch():
        k.WaitForSingleObject(handle,0xffffffff)
        stop.set()
        if not finished.wait(10):os._exit(2)
    finished=threading.Event()
    threading.Thread(target=watch,daemon=True).start()
    try:
        from night_runtime import solo_service
        solo_service.parent_pid=parent
        solo_service.main(['--profile','vanilla','--port','0','--journal',str(state/'bridge.sqlite'),
            '--rules-db',str(state/'rules.sqlite'),'--output',str(state/'telemetry.json')],stop_event=stop)
        print('Helper stopped')
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
    finally: finished.set()

if __name__=='__main__':start()
