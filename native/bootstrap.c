#define NR_BUILD
#include "flask_source.h"
#include "rune_proc.h"
#include "growth_hud.h"
#include "transfer_source.h"
#include "bootstrap.h"
#include "team_observation.h"
#include "native_ipc.h"
#include "properties.h"
#include "native_hook.h"
#include "runtime_feed.h"
#include "inventory_provider.h"
#include "lineage_capture.h"
#include "creation_receipts.h"
#include "launch_origin.h"
#include "production_host.h"
#include "kill_marker.h"
#include "growth_feedback.h"
#include "general_effects.h"
#include "native_ordinary.h"
#include "combo_source.h"
#include "backlash_source.h"
#include <windows.h>
#include <stdio.h>
#include <string.h>

static HMODULE module;
/* Loader thread notifications can run on 64KiB stacks. Keep the full-path
 * buffer out of DllMain's frame, including its early-return paths. */
static wchar_t process_path[32768],startup_log_path[32768];
static volatile LONG state,error_code,stop_requested;
static uint64_t process_started;
static nr_production_profile production_profile;
static nr_marker_profile marker_profile;
static nr_feedback_profile feedback_profile;
static nr_general_profile general_profile;
static nr_native_ordinary_profile ordinary_profile;
static nr_hud_profile hud_profile;
static nr_combo_profile combo_profile;
static nr_backlash_profile backlash_profile;
static nr_rune_proc_profile rune_proc_profile;
static void startup_log(const char *step,int result) {
    DWORD saved=GetLastError(),written;HANDLE file;char line[224];int count;
    if(!startup_log_path[0])return;
    count=_snprintf_s(line,sizeof(line),_TRUNCATE,"uptime_ms=%llu pid=%lu tid=%lu step=%s result=%d winerror=%lu\r\n",
        (unsigned long long)GetTickCount64(),GetCurrentProcessId(),GetCurrentThreadId(),step,result,saved);
    if(count>0) {
        file=CreateFileW(startup_log_path,FILE_APPEND_DATA,FILE_SHARE_READ|FILE_SHARE_WRITE,NULL,OPEN_ALWAYS,FILE_ATTRIBUTE_NORMAL,NULL);
        if(file!=INVALID_HANDLE_VALUE){(void)WriteFile(file,line,(DWORD)count,&written,NULL);CloseHandle(file);}
    }
    SetLastError(saved);
}
#include "manager_helper.inc"
void nr_production_log_wait(const char *step,int result) {
    /* Repeated failure of the same optional reader should not cause per-frame disk writes. */
    static volatile LONG reader_phase,reader_slot;
    if(!strcmp(step,"attack_reader_check_failed") && InterlockedExchange(&reader_phase,result+1)==result+1)return;
    if(!strcmp(step,"attack_physical_reader_invalid") && (unsigned)result<6 && (InterlockedOr(&reader_slot,1L<<result)&(1L<<result)))return;
    startup_log(step,result);
}
static void on_phase(uint64_t run_ms,uint32_t thread,uint32_t group){nr_inventory_provider_phase(run_ms,thread,group);nr_provider_phase();nr_creation_phase(run_ms,thread,group);nr_production_phase();nr_properties_refresh();(void)nr_runtime_on_phase();nr_feedback_phase();nr_hud_phase();nr_transfer_phase();}
#include "role_pair_lookup.inc"
static DWORD WINAPI bootstrap(void *unused) {
    wchar_t path[32768],*slash,pipe[160];HANDLE config_file;DWORD got;nr_bootstrap_config config;FILETIME created,exited,kernel,user;
    uint64_t deadline=0,capture_deadline=0,stop_deadline=0;void *image=GetModuleHandleW(NULL);HMODULE pinned;
    int registered=0,result,capturing=0,continuous=0,scheduler_failed=0,wait_logged=0,parry_observer=0,rescue_observer=0,observation_only=0;uint32_t last_scheduler_reason=UINT32_MAX;(void)unused;
    if(!GetModuleFileNameW(module,path,32768))return 0;
    slash=wcsrchr(path,L'\\');if(!slash)return 0;
    wcscpy_s(startup_log_path,32768,path);
    wcscpy_s(startup_log_path+(slash+1-path),32768-(size_t)(slash+1-path),L"nightembers-runtime-startup.log");
    startup_log("bootstrap_begin",0);
    wcscpy_s(slash+1,32768-(size_t)(slash+1-path),L"bootstrap.bin");
    config_file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
    if(config_file==INVALID_HANDLE_VALUE){startup_log("bootstrap_config_missing",0);return 0;}
    memset(&config,0,sizeof(config));result=ReadFile(config_file,&config,sizeof(config),&got,NULL);CloseHandle(config_file);
    parry_observer=config.abi==17;rescue_observer=config.abi==18;observation_only=parry_observer || rescue_observer;
    continuous=((config.abi>=2 && config.abi<=11) || config.abi>=13 && config.abi<=16 || config.abi==19) && config.capture_seconds==NR_CONTINUOUS_EVENTS;
    if(!result || got!=sizeof(config) || config.magic!=NR_BOOTSTRAP_MAGIC || config.abi<1 || config.abi>19 || config.abi==12 ||
       (config.abi==2 && !continuous) || (config.abi==3 && !config.capture_seconds) ||
       (config.abi>=4 && !observation_only && (!continuous || config.phase_probe!=1)) ||
       (!continuous && config.capture_seconds>900) || config.phase_probe>1){startup_log("bootstrap_config_invalid",1);InterlockedExchange(&error_code,1);return 0;}
    if(observation_only) {
        nr_route_profile empty_route={0};nr_scheduler_profile empty_scheduler={0};
        if(!config.capture_seconds || config.phase_probe || memcmp(&config.route,&empty_route,sizeof(empty_route)) ||
           memcmp(&config.scheduler,&empty_scheduler,sizeof(empty_scheduler))) {
            startup_log("observation_config_invalid",1);InterlockedExchange(&error_code,1);return 0;
        }
    }
    startup_log("bootstrap_config_capture_seconds",(int)config.capture_seconds);
    if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_PIN,(LPCWSTR)(uintptr_t)&bootstrap,&pinned)){startup_log("module_pin_failed",5);InterlockedExchange(&error_code,5);return 0;}
    if(observation_only)goto start_ipc;
    /* ME3 loads the owner first, but both DLLs initialize on worker threads.
     * Do not mutate its input image while its exact-entry guards are running. */
    deadline=GetTickCount64()+60000;
    do {result=nr_reward_owner_ready(image);if(result!=NR_PENDING)break;Sleep(10);}while(GetTickCount64()<deadline);
    startup_log("reward_owner_ready",result);
    if(result!=NR_APPLIED){InterlockedExchange(&error_code,28);return 0;}
    result=nr_route_prepare(image,&config.route);
    startup_log("route_prepare",result);
    if(result!=NR_PENDING){InterlockedExchange(&error_code,2);return 0;}
    if(config.abi>=4) {
        unsigned char extra;DWORD extra_got=0;
        wcscpy_s(slash+1,32768-(size_t)(slash+1-path),L"production-profile.bin");
        config_file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
        if(config_file==INVALID_HANDLE_VALUE){startup_log("production_profile_missing",10);InterlockedExchange(&error_code,10);return 0;}
        result=ReadFile(config_file,&production_profile,sizeof(production_profile),&got,NULL) && ReadFile(config_file,&extra,1,&extra_got,NULL);
        CloseHandle(config_file);
        if(!result || got!=sizeof(production_profile) || extra_got || nr_production_begin(image,&production_profile)!=NR_PENDING) {
            startup_log("production_profile_invalid",10);InterlockedExchange(&error_code,10);return 0;
        }
        startup_log("production_candidate_enabled",1);
        startup_log("role_pair_lookup",install_role_pair_lookup(image));
    }
    if(config.abi>=5) {
        unsigned char extra;DWORD extra_got=0;
        wcscpy_s(slash+1,32768-(size_t)(slash+1-path),L"kill-marker-profile.bin");
        config_file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
        if(config_file==INVALID_HANDLE_VALUE){startup_log("kill_marker_profile_missing",11);InterlockedExchange(&error_code,11);return 0;}
        result=ReadFile(config_file,&marker_profile,sizeof(marker_profile),&got,NULL) && ReadFile(config_file,&extra,1,&extra_got,NULL);
        CloseHandle(config_file);
        if(!result || got!=sizeof(marker_profile) || extra_got || nr_marker_begin(image,&marker_profile)!=NR_PENDING) {
            startup_log("kill_marker_profile_invalid",11);InterlockedExchange(&error_code,11);return 0;
        }
        startup_log("kill_marker_observation_candidate_enabled",1);
        if(config.abi>=16 && nr_growth_begin(image)!=NR_PENDING) {
            startup_log("native_growth_source_invalid",23);InterlockedExchange(&error_code,23);return 0;
        }
    }
    if(config.abi>=6) {
        unsigned char extra;DWORD extra_got=0;
        wcscpy_s(slash+1,32768-(size_t)(slash+1-path),L"growth-feedback-profile.bin");
        config_file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
        if(config_file==INVALID_HANDLE_VALUE){startup_log("growth_feedback_profile_missing",12);InterlockedExchange(&error_code,12);return 0;}
        result=ReadFile(config_file,&feedback_profile,sizeof(feedback_profile),&got,NULL) && ReadFile(config_file,&extra,1,&extra_got,NULL);
        CloseHandle(config_file);
        if(!result || got!=sizeof(feedback_profile) || extra_got || nr_feedback_begin(image,&feedback_profile)!=NR_PENDING) {
            startup_log("growth_feedback_profile_invalid",12);InterlockedExchange(&error_code,12);return 0;
        }
        startup_log("growth_feedback_enabled",1);
    }
    if(config.abi>=7) {
        unsigned char extra;DWORD extra_got=0;
        wcscpy_s(slash+1,32768-(size_t)(slash+1-path),L"general-effects-profile.bin");
        config_file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
        if(config_file==INVALID_HANDLE_VALUE){startup_log("general_effects_profile_missing",13);InterlockedExchange(&error_code,13);return 0;}
        result=ReadFile(config_file,&general_profile,sizeof(general_profile),&got,NULL) && ReadFile(config_file,&extra,1,&extra_got,NULL);
        CloseHandle(config_file);
        if(!result || got!=sizeof(general_profile) || extra_got || nr_general_begin(image,&general_profile)!=NR_PENDING) {
            startup_log("general_effects_profile_invalid",13);InterlockedExchange(&error_code,13);return 0;
        }
        startup_log("general_effects_enabled",1);
    }
    if(config.abi>=8) {
        unsigned char extra;DWORD extra_got=0;
        wcscpy_s(slash+1,32768-(size_t)(slash+1-path),L"native-ordinary-profile.bin");
        config_file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
        if(config_file==INVALID_HANDLE_VALUE){startup_log("native_ordinary_profile_missing",14);InterlockedExchange(&error_code,14);return 0;}
        result=ReadFile(config_file,&ordinary_profile,sizeof(ordinary_profile),&got,NULL) && ReadFile(config_file,&extra,1,&extra_got,NULL);
        CloseHandle(config_file);
        if(!result || got!=sizeof(ordinary_profile) || extra_got || nr_native_ordinary_begin(image,&ordinary_profile)!=NR_PENDING) {
            startup_log("native_ordinary_profile_invalid",14);InterlockedExchange(&error_code,14);return 0;
        }
        startup_log("native_ordinary_enabled",1);
    }
    if(config.abi>=9 && nr_flask_begin(image)!=NR_PENDING) {startup_log("flask_route_invalid",15);InterlockedExchange(&error_code,15);return 0;}
    if(config.abi>=10) {
        unsigned char extra;DWORD extra_got=0;
        wcscpy_s(slash+1,32768-(size_t)(slash+1-path),L"growth-hud-profile.bin");
        config_file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
        if(config_file==INVALID_HANDLE_VALUE){startup_log("growth_hud_profile_missing",16);InterlockedExchange(&error_code,16);return 0;}
        result=ReadFile(config_file,&hud_profile,sizeof(hud_profile),&got,NULL) && ReadFile(config_file,&extra,1,&extra_got,NULL);CloseHandle(config_file);
        if(!result || got!=sizeof(hud_profile) || extra_got || nr_hud_begin(image,&hud_profile)!=NR_PENDING){startup_log("growth_hud_profile_invalid",16);InterlockedExchange(&error_code,16);return 0;}
    }
    if(config.abi>=13) {
        unsigned char extra;DWORD extra_got=0;
        wcscpy_s(slash+1,32768-(size_t)(slash+1-path),L"combo-profile.bin");
        config_file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
        if(config_file==INVALID_HANDLE_VALUE){startup_log("combo_profile_missing",17);InterlockedExchange(&error_code,17);return 0;}
        result=ReadFile(config_file,&combo_profile,sizeof(combo_profile),&got,NULL) && ReadFile(config_file,&extra,1,&extra_got,NULL);CloseHandle(config_file);
        if(!result || got!=sizeof(combo_profile) || extra_got || nr_combo_begin(image,&combo_profile)!=NR_PENDING){startup_log("combo_profile_invalid",17);InterlockedExchange(&error_code,17);return 0;}
    }
    if(config.abi==14 || config.abi==19) {
        unsigned char extra;DWORD extra_got=0;const char *failure=NULL;
        wcscpy_s(slash+1,32768-(size_t)(slash+1-path),L"backlash-profile.bin");
        config_file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
        if(config_file==INVALID_HANDLE_VALUE)failure="backlash_profile_missing";
        else {
            result=ReadFile(config_file,&backlash_profile,sizeof(backlash_profile),&got,NULL) && ReadFile(config_file,&extra,1,&extra_got,NULL);
            CloseHandle(config_file);
            if(!result || got!=sizeof(backlash_profile) || extra_got)failure="backlash_profile_read_failed";
            else if(nr_backlash_begin(image,&backlash_profile)!=NR_PENDING)failure="backlash_profile_rejected";
        }
        if(failure) {
            startup_log(failure,18);
            if(config.abi==14){InterlockedExchange(&error_code,18);return 0;}
        }
    }
    if(config.abi>=15) {
        unsigned char extra;DWORD extra_got=0;
        wcscpy_s(slash+1,32768-(size_t)(slash+1-path),L"rune-proc-profile.bin");
        config_file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
        if(config_file==INVALID_HANDLE_VALUE){startup_log("rune_proc_profile_missing",22);InterlockedExchange(&error_code,22);return 0;}
        result=ReadFile(config_file,&rune_proc_profile,sizeof(rune_proc_profile),&got,NULL) && ReadFile(config_file,&extra,1,&extra_got,NULL);
        CloseHandle(config_file);
        if(!result || got!=sizeof(rune_proc_profile) || extra_got || nr_rune_proc_begin(image,&rune_proc_profile)!=NR_PENDING) {
            startup_log("rune_proc_profile_invalid",22);InterlockedExchange(&error_code,22);return 0;
        }
        startup_log("rune_proc_opportunity_enabled",1);
    }
start_ipc:
    nr_team_observation_begin(image);
    if(!GetProcessTimes(GetCurrentProcess(),&created,&exited,&kernel,&user)){InterlockedExchange(&error_code,3);return 0;}
    process_started=((uint64_t)created.dwHighDateTime<<32)|created.dwLowDateTime;
    swprintf_s(pipe,160,L"\\\\.\\pipe\\Nightembers-Growth-ME3-%lu-%llu",GetCurrentProcessId(),(unsigned long long)process_started);
    result=observation_only?nr_ipc_start_observer(pipe):nr_ipc_start(pipe);startup_log("ipc_start",result);
    if(result!=NR_PENDING){InterlockedExchange(&error_code,4);return 0;}
    InterlockedExchange(&state,1);
    if(config.capture_seconds) {
        nr_full_capture_profile full;nr_growth_rescue_capture_profile combined;nr_rescue_capture_profile rescue;nr_parry_capture_profile parry;nr_capture_profile profile;nr_lineage_profile lineage;nr_lifecycle_profile lifecycle;nr_effect_profile effects;nr_marker_capture_profile markers;nr_transfer_capture_profile transfers;unsigned char extra;DWORD extra_got=0;int extended=0;
        wcscpy_s(slash+1,32768-(size_t)(slash+1-path),config.abi==19?L"growth-rescue-capture-profile.bin":rescue_observer?L"rescue-observation-capture-profile.bin":parry_observer?L"parry-capture-profile.bin":config.abi>=11?L"transfer-capture-profile.bin":config.abi>=5?L"kill-marker-capture-profile.bin":config.abi>=3?L"effect-profile.bin":L"lifecycle-profile.bin");
        config_file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
        if(config_file!=INVALID_HANDLE_VALUE)extended=config.abi==19?8:rescue_observer?7:parry_observer?6:config.abi>=11?5:config.abi>=5?4:config.abi>=3?3:2;
        else if(config.abi<3 && GetLastError()==ERROR_FILE_NOT_FOUND) {
            wcscpy_s(slash+1,32768-(size_t)(slash+1-path),L"lineage-profile.bin");
            config_file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
            if(config_file!=INVALID_HANDLE_VALUE)extended=1;
        }
        if(config.abi<3 && config_file==INVALID_HANDLE_VALUE && GetLastError()==ERROR_FILE_NOT_FOUND) {
            wcscpy_s(slash+1,32768-(size_t)(slash+1-path),L"capture-profile.bin");
            config_file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
        }
        if(config_file==INVALID_HANDLE_VALUE){InterlockedExchange(&error_code,6);return 0;}
        if(extended==8 && GetFileSize(config_file,NULL)==sizeof(full))extended=9;
        result=extended==9?ReadFile(config_file,&full,sizeof(full),&got,NULL):extended==8?ReadFile(config_file,&combined,sizeof(combined),&got,NULL):extended==7?ReadFile(config_file,&rescue,sizeof(rescue),&got,NULL):extended==6?ReadFile(config_file,&parry,sizeof(parry),&got,NULL):extended==5?ReadFile(config_file,&transfers,sizeof(transfers),&got,NULL):extended==4?ReadFile(config_file,&markers,sizeof(markers),&got,NULL):extended==3?ReadFile(config_file,&effects,sizeof(effects),&got,NULL):extended==2?ReadFile(config_file,&lifecycle,sizeof(lifecycle),&got,NULL):extended==1?ReadFile(config_file,&lineage,sizeof(lineage),&got,NULL):ReadFile(config_file,&profile,sizeof(profile),&got,NULL);
        result=result && ReadFile(config_file,&extra,1,&extra_got,NULL);CloseHandle(config_file);
        if(!result || got!=(extended==9?sizeof(full):extended==8?sizeof(combined):extended==7?sizeof(rescue):extended==6?sizeof(parry):extended==5?sizeof(transfers):extended==4?sizeof(markers):extended==3?sizeof(effects):extended==2?sizeof(lifecycle):extended==1?sizeof(lineage):sizeof(profile)) || extra_got){startup_log("capture_profile_invalid",6);InterlockedExchange(&error_code,6);return 0;}
        if(continuous && extended<2){startup_log("continuous_requires_lifecycle_profile",6);InterlockedExchange(&error_code,6);return 0;}
        startup_log(extended?"lineage_capture_begin":"paired_capture_begin",0);
        deadline=GetTickCount64()+3000;
        do {result=extended==9?nr_hook_full_start(image,&full):extended==8?nr_hook_growth_rescue_start(image,&combined):extended==7?nr_hook_rescue_start(image,&rescue):extended==6?nr_hook_parry_start(image,&parry):extended==5?nr_hook_transfer_start(image,&transfers):extended==4?nr_hook_marker_start(image,&markers):extended==3?nr_hook_effects_start(image,&effects):extended==2?nr_hook_lifecycle_start(image,&lifecycle):extended==1?nr_hook_lineage_start(image,&lineage):nr_hook_capture_start(image,&profile);if(result!=NR_FULL)break;Sleep(10);}while(GetTickCount64()<deadline);
        startup_log("capture_start",result);
        if(result!=NR_PENDING){startup_log("capture_refused_rva",(int)nr_hook_capture_refused_rva());InterlockedExchange(&error_code,6);return 0;}
        capturing=1;if(!continuous)capture_deadline=GetTickCount64()+(uint64_t)config.capture_seconds*1000;
    }
    if(config.phase_probe)deadline=GetTickCount64()+30000;
    /* Capturing hosts keep waiting for late engine readiness for their own
     * capture lifetime. No second engine registration after any attempt. */
    while(capturing || (config.phase_probe && !registered && !scheduler_failed && !InterlockedCompareExchange(&stop_requested,0,0) && GetTickCount64()<deadline)) {
        static int manager_started;
        static nr_launch_origin launch;
        if(!manager_started){
            nr_origin_read(&launch);
            if(launch.status==1){manager_started=1;manager_start(module);}
        }
        nr_capture_status observed;uint64_t now=GetTickCount64();nr_hook_capture_status(&observed);
        if(config.phase_probe && !registered && !scheduler_failed && !stop_deadline && !InterlockedCompareExchange(&stop_requested,0,0)) {
            nr_scheduler_diagnostic detail;result=nr_scheduler_register(image,&config.scheduler,on_phase);nr_scheduler_diagnose(&detail);
            if(detail.reason!=last_scheduler_reason){startup_log("scheduler_stage",(int)detail.reason);last_scheduler_reason=detail.reason;}
            if(detail.accepted){registered=1;InterlockedExchange(&state,2);startup_log("scheduler_registration_accepted",result);}
            else if(result!=NR_PENDING){scheduler_failed=1;InterlockedExchange(&state,3);InterlockedExchange(&error_code,8);startup_log("scheduler_registration_failed",result);}
            else if(now>=deadline && !wait_logged){wait_logged=1;startup_log("scheduler_still_waiting",(int)detail.reason);}
        }
        if(!capturing){Sleep(100);continue;}
        if(!stop_deadline && ((capture_deadline && now>=capture_deadline) || InterlockedCompareExchange(&stop_requested,0,0) || observed.state==NR_CAPTURE_STOPPING)) {
            (void)nr_hook_capture_request_stop();stop_deadline=now+5000;
        }
        if(stop_deadline) {
            result=nr_hook_capture_poll_stop();
            if(result==NR_APPLIED){startup_log("capture_stop",result);break;}
            if(result!=NR_PENDING || now>=stop_deadline){startup_log("capture_stop_incomplete",result);InterlockedExchange(&error_code,7);break;}
        }
        Sleep(100);
    }
    if(config.phase_probe && !registered && !scheduler_failed){InterlockedExchange(&state,3);startup_log("scheduler_wait_ended_without_registration",0);}
    startup_log("bootstrap_return",(int)InterlockedCompareExchange(&error_code,0,0));return 0;
}
NR_API int nr_bootstrap_read(nr_bootstrap_observation *out) {
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->state=(uint32_t)InterlockedCompareExchange(&state,0,0);
    out->error=(uint32_t)InterlockedCompareExchange(&error_code,0,0);out->process_started=process_started;nr_scheduler_read(&out->scheduler);return NR_APPLIED;
}
NR_API int nr_bootstrap_stop(void) {InterlockedExchange(&stop_requested,1);(void)nr_hook_capture_request_stop();(void)nr_hook_capture_poll_stop();(void)nr_scheduler_request_stop();return nr_ipc_stop();}
BOOL WINAPI DllMain(HINSTANCE current,DWORD reason,LPVOID reserved) {
    wchar_t *name;HANDLE thread;DWORD length;(void)reserved;
    if(reason!=DLL_PROCESS_ATTACH)return TRUE;
    module=current;
    nr_origin_module(current);
    /* /MT and static TLS require thread attach/detach notifications. */
    length=GetModuleFileNameW(NULL,process_path,32768);
    if(!length || length>=32768)return TRUE;
    name=wcsrchr(process_path,L'\\');name=name?name+1:process_path;
    if(_wcsicmp(name,L"nightreign.exe"))return TRUE;
    /* Work occurs after DllMain returns; no engine call under loader lock.
     * No config means no host. phase_probe=0 never registers a game task. */
    thread=CreateThread(NULL,0,bootstrap,NULL,0,NULL);if(thread)CloseHandle(thread);return TRUE;
}
