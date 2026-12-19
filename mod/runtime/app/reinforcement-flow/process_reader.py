"""Discover the game through read-only Windows APIs, without PowerShell MainModule."""
import ctypes,os
import struct
from ctypes import wintypes as w
class GameProcessUnavailable(RuntimeError):
 """The game has not started or its main module is still loading."""

class PROCESSENTRY32W(ctypes.Structure):
 _fields_=[('dwSize',w.DWORD),('cntUsage',w.DWORD),('th32ProcessID',w.DWORD),('th32DefaultHeapID',ctypes.c_size_t),('th32ModuleID',w.DWORD),('cntThreads',w.DWORD),('th32ParentProcessID',w.DWORD),('pcPriClassBase',w.LONG),('dwFlags',w.DWORD),('szExeFile',w.WCHAR*260)]
class MODULEENTRY32W(ctypes.Structure):
 _fields_=[('dwSize',w.DWORD),('th32ModuleID',w.DWORD),('th32ProcessID',w.DWORD),('GlblcntUsage',w.DWORD),('ProccntUsage',w.DWORD),('modBaseAddr',ctypes.c_void_p),('modBaseSize',w.DWORD),('hModule',w.HMODULE),('szModule',w.WCHAR*256),('szExePath',w.WCHAR*260)]
def appcontainer_state():
 """Read our own token; an isolated process list cannot establish game absence."""
 k=ctypes.WinDLL('kernel32',use_last_error=True);a=ctypes.WinDLL('advapi32',use_last_error=True)
 k.GetCurrentProcess.restype=w.HANDLE;k.CloseHandle.argtypes=[w.HANDLE];k.CloseHandle.restype=w.BOOL
 a.OpenProcessToken.argtypes=[w.HANDLE,w.DWORD,ctypes.POINTER(w.HANDLE)];a.OpenProcessToken.restype=w.BOOL
 a.GetTokenInformation.argtypes=[w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD,ctypes.POINTER(w.DWORD)];a.GetTokenInformation.restype=w.BOOL
 token=w.HANDLE()
 if not a.OpenProcessToken(k.GetCurrentProcess(),8,ctypes.byref(token)):raise OSError(ctypes.get_last_error(),'无法确认采样进程的沙箱状态，不能据此判断游戏未运行。')
 try:
  value=w.DWORD();length=w.DWORD()
  if not a.GetTokenInformation(token,29,ctypes.byref(value),ctypes.sizeof(value),ctypes.byref(length)) or length.value!=ctypes.sizeof(value):raise OSError(ctypes.get_last_error(),'无法读取TokenIsAppContainer，不能据此判断游戏未运行。')
  return bool(value.value)
 finally:k.CloseHandle(token)

def process_info():
 if os.name!='nt' or ctypes.sizeof(ctypes.c_void_p)!=8:raise RuntimeError('需要64位Windows和Python。')
 if appcontainer_state():raise RuntimeError('采样进程处于AppContainer沙箱，无法确认外部游戏状态；请通过已授权的非沙箱采样入口运行，无需重启游戏。')
 k=ctypes.WinDLL('kernel32',use_last_error=True)
 k.CreateToolhelp32Snapshot.argtypes=[w.DWORD,w.DWORD];k.CreateToolhelp32Snapshot.restype=w.HANDLE
 k.CloseHandle.argtypes=[w.HANDLE];k.CloseHandle.restype=w.BOOL
 k.Process32FirstW.argtypes=[w.HANDLE,ctypes.POINTER(PROCESSENTRY32W)];k.Process32NextW.argtypes=k.Process32FirstW.argtypes
 k.Module32FirstW.argtypes=[w.HANDLE,ctypes.POINTER(MODULEENTRY32W)];k.Module32NextW.argtypes=k.Module32FirstW.argtypes
 k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
 k.GetProcessTimes.argtypes=[w.HANDLE]+[ctypes.POINTER(w.FILETIME)]*4;k.GetProcessTimes.restype=w.BOOL
 def snapshot(flags,pid):
  h=k.CreateToolhelp32Snapshot(flags,pid)
  if h==ctypes.c_void_p(-1).value:raise OSError(ctypes.get_last_error(),'无法只读枚举游戏模块，请确认采样器与游戏运行权限一致。')
  return h
 h=snapshot(2,0);pids=[]
 try:
  e=PROCESSENTRY32W();e.dwSize=ctypes.sizeof(e);ok=k.Process32FirstW(h,ctypes.byref(e))
  while ok:
   if e.szExeFile.lower()=='nightreign.exe':pids.append(e.th32ProcessID)
   ok=k.Process32NextW(h,ctypes.byref(e))
 finally:k.CloseHandle(h)
 if not pids:raise GameProcessUnavailable('游戏尚未启动，等待游戏进程。')
 if len(pids)!=1:raise GameProcessUnavailable('检测到多个游戏进程，等待唯一的游戏进程。')
 pid=pids[0];handle=k.OpenProcess(0x1000,False,pid)
 if not handle:raise OSError(ctypes.get_last_error(),'无法只读查询游戏进程。')
 try:
  times=[w.FILETIME() for _ in range(4)]
  if not k.GetProcessTimes(handle,*[ctypes.byref(t) for t in times]):raise OSError(ctypes.get_last_error(),'无法确认游戏进程启动时间。')
  started=(times[0].dwHighDateTime<<32)|times[0].dwLowDateTime
 finally:k.CloseHandle(handle)
 h=snapshot(0x18,pid)
 try:
  e=MODULEENTRY32W();e.dwSize=ctypes.sizeof(e);ok=k.Module32FirstW(h,ctypes.byref(e))
  while ok:
   if e.szModule.lower()=='nightreign.exe':return dict(pid=pid,process_started=started,path=e.szExePath,base=e.modBaseAddr,size=e.modBaseSize)
   ok=k.Module32NextW(h,ctypes.byref(e))
 finally:k.CloseHandle(h)
 raise GameProcessUnavailable('游戏主模块尚未就绪，请稍后重试。')


class ReadOnlyProcess:
 """One pinned Windows process generation; no write or remote-call capability."""
 def __init__(self,pid,process_started=None):
  if os.name!='nt' or ctypes.sizeof(ctypes.c_void_p)!=8:raise RuntimeError('需要64位Windows和Python。')
  self.k=ctypes.WinDLL('kernel32',use_last_error=True)
  self.k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];self.k.OpenProcess.restype=w.HANDLE
  self.k.CloseHandle.argtypes=[w.HANDLE];self.k.CloseHandle.restype=w.BOOL
  self.k.ReadProcessMemory.argtypes=[w.HANDLE,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_size_t,ctypes.POINTER(ctypes.c_size_t)]
  self.k.ReadProcessMemory.restype=w.BOOL
  self.k.GetProcessTimes.argtypes=[w.HANDLE]+[ctypes.POINTER(w.FILETIME)]*4;self.k.GetProcessTimes.restype=w.BOOL
  self.k.GetExitCodeProcess.argtypes=[w.HANDLE,ctypes.POINTER(w.DWORD)];self.k.GetExitCodeProcess.restype=w.BOOL
  self.handle=self.k.OpenProcess(0x10|0x1000,False,pid)
  if not self.handle:raise OSError(ctypes.get_last_error(),'无法只读打开游戏进程')
  try:
   times=[w.FILETIME() for _ in range(4)]
   if not self.k.GetProcessTimes(self.handle,*[ctypes.byref(t) for t in times]):raise OSError(ctypes.get_last_error(),'无法确认进程代次')
   self.started=(times[0].dwHighDateTime<<32)|times[0].dwLowDateTime
   if process_started is not None and process_started!=self.started:raise RuntimeError('PID已被复用，停止读取')
  except BaseException:self.close();raise

 def alive(self):
  code=w.DWORD()
  return bool(self.handle and self.k.GetExitCodeProcess(self.handle,ctypes.byref(code)) and code.value==259)

 def read(self,address,size):
  if not 0x10000<=address<0x0000800000000000 or not 0<size<=65536 or address+size>0x0000800000000000:raise ValueError('无效的读取范围')
  if not self.alive():raise OSError('原游戏进程已退出')
  buf=ctypes.create_string_buffer(size);actual=ctypes.c_size_t()
  if not self.k.ReadProcessMemory(self.handle,address,buf,size,ctypes.byref(actual)) or actual.value!=size:raise OSError(ctypes.get_last_error(),'游戏内存读取失败或不完整')
  return buf.raw

 def u64(self,address):return struct.unpack('<Q',self.read(address,8))[0]

 def close(self):
  if self.handle:self.k.CloseHandle(self.handle);self.handle=None

 def __enter__(self):return self
 def __exit__(self,*args):self.close()
