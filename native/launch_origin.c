#define NR_BUILD
#include "launch_origin.h"
#include <windows.h>
#include <intrin.h>
#include <string.h>
#include <ctype.h>

static SRWLOCK origin_lock=SRWLOCK_INIT;
static HMODULE self_module;
static nr_launch_origin observed;
/* No full-path/config buffers on loader or game threads' small stacks. */
static wchar_t env_json[NR_ORIGIN_PATH*2],declared_host[NR_ORIGIN_PATH];
static unsigned char second_read[NR_ORIGIN_CONFIG];
void nr_origin_module(void *module){self_module=module;}
static int hex4(wchar_t c) {
    if(c>=L'0' && c<=L'9')return c-L'0';
    if(c>=L'a' && c<=L'f')return c-L'a'+10;
    if(c>=L'A' && c<=L'F')return c-L'A'+10;
    return -1;
}
/* me3-env serializes launcher variables as JSON strings, not bare paths. */
static int json_env(const wchar_t *name,wchar_t *out) {
    DWORD n=GetEnvironmentVariableW(name,env_json,NR_ORIGIN_PATH*2);size_t i=1,k=0;
    if(n<2 || n>=NR_ORIGIN_PATH*2 || env_json[0]!=L'"' || env_json[n-1]!=L'"')return 0;
    while(i<n-1 && k<NR_ORIGIN_PATH-1) {
        wchar_t c=env_json[i++];
        if(c==L'\\') {
            int j,v=0;c=env_json[i++];
            if(c==L'u') {
                if(i+4>n-1)return 0;
                for(j=0;j<4;j++){int digit=hex4(env_json[i++]);if(digit<0)return 0;v=v*16+digit;}
                c=(wchar_t)v;
            }else if(c!=L'"' && c!=L'\\' && c!=L'/')return 0;
        } else if(c==L'"')return 0;
        if(c<32)return 0;out[k++]=c;
    }
    out[k]=0;return i==n-1 && k>0;
}
static int same_file(const wchar_t *a,const wchar_t *b) {
    HANDLE x,y;BY_HANDLE_FILE_INFORMATION left,right;int result=0;
    x=CreateFileW(a,FILE_READ_ATTRIBUTES,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
    y=CreateFileW(b,FILE_READ_ATTRIBUTES,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
    if(x!=INVALID_HANDLE_VALUE && y!=INVALID_HANDLE_VALUE && GetFileInformationByHandle(x,&left) && GetFileInformationByHandle(y,&right))
        result=left.dwVolumeSerialNumber==right.dwVolumeSerialNumber && left.nFileIndexHigh==right.nFileIndexHigh && left.nFileIndexLow==right.nFileIndexLow;
    if(x!=INVALID_HANDLE_VALUE)CloseHandle(x);if(y!=INVALID_HANDLE_VALUE)CloseHandle(y);return result;
}
/* ME3 0.13's actual native-loader callback. This is not an RPC. The caller's
 * loaded module must be the launcher's declared mod host, using file identity.
 * Python subsequently parses this exact stable attach config and checks that
 * it names THIS loaded native. Environment strings alone never admit a save. */
__declspec(dllexport) unsigned char modengine_ext_init(void *connector,void **extension) {
    HMODULE caller=NULL;void *address=_ReturnAddress();HANDLE file=INVALID_HANDLE_VALUE;
    FILETIME create,exit,kernel,user;ULARGE_INTEGER time;DWORD got=0,again=0;LARGE_INTEGER size;unsigned char extra;int result=0;
    if(extension)*extension=NULL;
    AcquireSRWLockExclusive(&origin_lock);memset(&observed,0,sizeof(observed));observed.abi=1;observed.reason=1;
    if(!connector || !self_module || !GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,(const wchar_t*)address,&caller) || caller==self_module)goto done;
    observed.reason=2;
    {DWORD a=GetModuleFileNameW(caller,observed.host_module,NR_ORIGIN_PATH),b=GetModuleFileNameW(self_module,observed.self_module,NR_ORIGIN_PATH);
    if(!a || a>=NR_ORIGIN_PATH || !b || b>=NR_ORIGIN_PATH ||
       !json_env(L"ME3_LAUNCHER_HOST_DLL",declared_host) || !same_file(declared_host,observed.host_module))goto done;
    }
    /* A compatible host filename plus actual in-host call, not a self-supplied
     * path in a JSON packet. Unknown launchers remain explicitly unsupported. */
    {const wchar_t *name=wcsrchr(observed.host_module,L'\\');if(!name || _wcsicmp(name+1,L"me3_mod_host.dll"))goto done;}
    observed.reason=3;if(!json_env(L"ME3_LAUNCHER_HOST_CONFIG_PATH",observed.config_path))goto done;
    {DWORD n=GetEnvironmentVariableW(L"APPDATA",observed.appdata,NR_ORIGIN_PATH);if(!n || n>=NR_ORIGIN_PATH)goto done;}
    /* ME3 keeps its temporary config open with write/delete access. Sharing
     * those accesses grants us no writes; stable double reads still apply. */
    file=CreateFileW(observed.config_path,GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
    if(file==INVALID_HANDLE_VALUE || !GetFileSizeEx(file,&size) || size.QuadPart<2 || size.QuadPart>=NR_ORIGIN_CONFIG)goto done;
    observed.reason=4;
    if(!ReadFile(file,observed.config,(DWORD)size.QuadPart,&got,NULL) || got!=(DWORD)size.QuadPart || !SetFilePointerEx(file,(LARGE_INTEGER){0},NULL,FILE_BEGIN) ||
       !ReadFile(file,second_read,got,&again,NULL) || again!=got || memcmp(observed.config,second_read,got) ||
       !ReadFile(file,&extra,1,&again,NULL) || again || memchr(observed.config,0,got))goto done;
    if(!GetProcessTimes(GetCurrentProcess(),&create,&exit,&kernel,&user))goto done;
    time.LowPart=create.dwLowDateTime;time.HighPart=create.dwHighDateTime;
    observed.process_started=time.QuadPart;observed.observed_ms=GetTickCount64();observed.caller_rva=(uint64_t)(uintptr_t)address-(uint64_t)(uintptr_t)caller;
    observed.config_size=got;observed.status=1;observed.reason=0;result=1;
done:if(file!=INVALID_HANDLE_VALUE)CloseHandle(file);ReleaseSRWLockExclusive(&origin_lock);return (unsigned char)result;
}
NR_API int nr_origin_read(nr_launch_origin *out) {
    if(!out)return NR_UNSUPPORTED;AcquireSRWLockShared(&origin_lock);*out=observed;out->abi=1;ReleaseSRWLockShared(&origin_lock);return NR_APPLIED;
}

NR_API int nr_redirector_read(nr_redirector_origin *out) {
    HMODULE module;HANDLE file=INVALID_HANDLE_VALUE;DWORD n,got,again;LARGE_INTEGER size;
    FILETIME a,b,c,d;ULARGE_INTEGER stamp;wchar_t ini[NR_ORIGIN_PATH],*dot;
    char text[4097],later[4097],*line,*next,*eq,*end;int seen=0,disabled=0;
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;out->reason=1;out->observed_ms=GetTickCount64();
    if(!GetProcessTimes(GetCurrentProcess(),&a,&b,&c,&d))return NR_APPLIED;
    stamp.LowPart=a.dwLowDateTime;stamp.HighPart=a.dwHighDateTime;out->process_started=stamp.QuadPart;
    module=GetModuleHandleW(L"cl_server_redirector.dll");if(!module)return NR_APPLIED;
    n=GetModuleFileNameW(module,out->module,NR_ORIGIN_PATH);if(!n || n>=NR_ORIGIN_PATH)return NR_APPLIED;
    wcscpy_s(ini,NR_ORIGIN_PATH,out->module);dot=wcsrchr(ini,L'.');if(!dot)return NR_APPLIED;
    wcscpy_s(dot,NR_ORIGIN_PATH-(size_t)(dot-ini),L".ini");out->reason=2;
    file=CreateFileW(ini,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
    if(file==INVALID_HANDLE_VALUE)return NR_APPLIED;
    if(!GetFileSizeEx(file,&size) || size.QuadPart<=0 || size.QuadPart>4096 ||
       !ReadFile(file,text,(DWORD)size.QuadPart,&got,NULL) || got!=(DWORD)size.QuadPart ||
       !SetFilePointerEx(file,(LARGE_INTEGER){0},NULL,FILE_BEGIN) || !ReadFile(file,later,got,&again,NULL) || again!=got || memcmp(text,later,got) || memchr(text,0,got))goto done;
    text[got]=0;line=text;out->reason=3;
    if(got>=3 && !memcmp(text,"\xef\xbb\xbf",3))line+=3;
    while(line && *line) {
        next=strchr(line,'\n');if(next)*next++=0;
        while(isspace((unsigned char)*line))line++;
        if(*line && *line!=';' && *line!='#' && (eq=strchr(line,'='))!=NULL) {
            *eq++=0;end=line+strlen(line);while(end>line && isspace((unsigned char)end[-1]))*--end=0;
            if(!strcmp(line,"CL_USE_ALT_SAVE")) {
                if(seen++)goto done;
                while(isspace((unsigned char)*eq))eq++;end=eq+strlen(eq);while(end>eq && isspace((unsigned char)end[-1]))*--end=0;
                disabled=!_stricmp(eq,"false");
            }
        }
        line=next;
    }
    if(seen!=1)goto done;out->reason=4;
    if(!disabled)goto done;
    out->status=1;out->reason=0;
done:CloseHandle(file);return NR_APPLIED;
}
