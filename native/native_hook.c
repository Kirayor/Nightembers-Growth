#define NR_BUILD
#include "native_hook.h"
#include "lineage_capture.h"
#include "creation_receipts.h"
#include "lifecycle_source.h"
#include "effect_probe.h"
#include "lineage_profile.inc"
#include "lifecycle_profile.inc"
#include "effect_profile.inc"
#include "kill_marker_capture.inc"
#include "transfer_source.h"
#include "pickup_observation.h"
#include "transfer_capture_profile.inc"
#include "parry_capture_profile.inc"
#include "rescue_capture_profile.inc"
#include "growth_rescue_capture_profile.inc"
#include "full_capture_profile.inc"
#include <windows.h>
#include <string.h>
#include "shared_reward_hooks.h"
#include "source_witness.h"

NR_API int nr_reward_owner_ready(void *base) {
 HMODULE module=GetModuleHandleW(L"NightembersRewards.dll");nr_shared_query_fn query;nr_shared_info info={0};
 if(!module)return NR_APPLIED;
 query=(nr_shared_query_fn)GetProcAddress(module,"NightembersSharedHookQuery");
 if(!query || !GetProcAddress(module,"NightembersSharedHookSwap"))return NR_UNSUPPORTED;
 if(!query(0x570410,&info))return NR_PENDING;
 if(info.abi!=1 || info.rva!=0x570410 || info.image!=(uint64_t)(uintptr_t)base || !info.original ||
    info.current!=info.original || !info.stolen || info.stolen>32 || !info.code_size || info.code_size>256)return NR_UNSUPPORTED;
 __try {if(memcmp((unsigned char*)base+info.rva,info.patch,info.stolen))return NR_UNSUPPORTED;}
 __except(EXCEPTION_EXECUTE_HANDLER){return NR_UNSUPPORTED;}
 return NR_APPLIED;
}
extern void nr_entry_thunk(void);
extern void nr_return_thunk(void);
void *nr_trampoline;
void *nr_return_trampoline;
volatile LONG nr_thunk_active;
static SRWLOCK hook_lock=SRWLOCK_INIT;
static unsigned char *site;
static unsigned char original[16],redirect[16];
static nr_entry_observation ring[256];
static uint64_t ordinal;
static nr_raw_invocation raw_ring[256];
static uint64_t raw_ordinal;
static uint32_t hook_kind;
static void *armed_controller;
static uint32_t armed_thread;
static uint64_t run_start;
static LONG entered;
static int installed;
static unsigned char *return_site,return_original[16],return_redirect[16];
static nr_capture_profile capture_profile;
static nr_capture_status capture_status;
static nr_call_result result_ring[1024];
static uint64_t result_sequence;
static volatile LONG capture_pending,capture_tracking,capture_stop_requested;
static int lineage_active;
typedef struct lineage_patch {unsigned char *address,*trampoline;uint32_t size;unsigned char original[32],redirect[32];} lineage_patch;
static lineage_patch lineage_patches[40];
static uint32_t lineage_patch_count;
static uint32_t capture_refused_rva;
NR_API uint32_t nr_hook_capture_refused_rva(void){return capture_refused_rva;}
static int capture_source_match(void *image,uint32_t rva,const unsigned char *prefix,uint32_t size){
 int matched=nr_source_matches(image,rva,prefix,size);if(!matched)capture_refused_rva=rva;return matched;
}
static uint64_t lineage_sequence;
static unsigned char *lineage_memory;
static size_t lineage_memory_size;
static unsigned char effect_trampoline_image[20*256];
static void lineage_emit_locked(nr_lineage_record*);
static int lineage_replace(int adding);
typedef struct pending_result {nr_call_result result;} pending_result;
typedef struct tracked_thread {HANDLE handle;uint32_t id,depth,lineage_depth;pending_result pending[32];nr_lineage_record lineage[32];} tracked_thread;
static tracked_thread tracked[128];
static __declspec(thread) tracked_thread *current_tracking;
static int capture_copy(void *out,const void *input,size_t size) {
    __try {memcpy(out,input,size);return 1;}
    __except(EXCEPTION_EXECUTE_HANDLER) {memset(out,0,size);return 0;}
}
static void result_emit_locked(nr_call_result *value) {
    value->sequence=++result_sequence;result_ring[(result_sequence-1)%1024]=*value;
    if(result_sequence>1024)capture_status.dropped++;
    if(value->state==NR_CALL_ABANDONED)capture_status.abandoned++;
    if(value->state==NR_CALL_ORPHAN_RETURN)capture_status.orphaned++;
    if(value->state==NR_CALL_DEPTH_OVERFLOW)capture_status.depth_overflow++;
}
static void result_emit(nr_call_result *value) {
    AcquireSRWLockExclusive(&hook_lock);result_emit_locked(value);ReleaseSRWLockExclusive(&hook_lock);
}
/* A retained handle names the original thread object even if its numeric ID
 * is later reused. Only a signaled object proves no callback can touch frames.
 * Never read dead thread TLS or dereference its former inventory pointers. */
static void reap_dead_locked(void) {
    uint32_t i;
    for(i=0;i<128;i++)if(tracked[i].handle && WaitForSingleObject(tracked[i].handle,0)==WAIT_OBJECT_0) {
        tracked_thread *thread=&tracked[i];
        while(thread->depth) {
            nr_call_result value=thread->pending[--thread->depth].result;
            value.state=NR_CALL_ABANDONED;value.reason=NR_REASON_THREAD_EXITED;value.return_ms=GetTickCount64();
            result_emit_locked(&value);InterlockedDecrement(&capture_pending);
        }
        while(thread->lineage_depth) {
            nr_lineage_record value=thread->lineage[--thread->lineage_depth];
            value.state=NR_CALL_ABANDONED;value.reason=NR_REASON_THREAD_EXITED;value.return_ms=GetTickCount64();
            lineage_emit_locked(&value);InterlockedDecrement(&capture_pending);
        }
        CloseHandle(thread->handle);thread->handle=NULL;thread->id=0;
    }
}
static tracked_thread *tracking_thread(void) {
    uint32_t i;tracked_thread *result=current_tracking;
    if(result)return result;
    AcquireSRWLockExclusive(&hook_lock);reap_dead_locked();
    for(i=0;i<128;i++)if(!tracked[i].handle) {
        HANDLE handle=NULL;
        if(DuplicateHandle(GetCurrentProcess(),GetCurrentThread(),GetCurrentProcess(),&handle,SYNCHRONIZE,FALSE,0)) {
            result=&tracked[i];result->handle=handle;result->id=GetCurrentThreadId();result->depth=0;result->lineage_depth=0;current_tracking=result;
        }
        break;
    }
    ReleaseSRWLockExclusive(&hook_lock);return result;
}
static void inventory_snapshot(nr_call_result *value,int after) {
    uintptr_t owner=(uintptr_t)value->entry.args[0],input=(uintptr_t)value->entry.args[1];
    unsigned char *owner_raw=after?value->owner_after:value->owner_before,*inventory=after?value->inventory_after:value->inventory_before;
    uint32_t bit=after?16:1;unsigned char again[80];uint32_t status=0,input_id=0;
    if(capture_copy(owner_raw,(void*)(owner+capture_profile.owner_raw_offset),64))value->readable|=bit;
    if(capture_copy(inventory,(void*)(owner+capture_profile.inventory_offset),80) &&
       capture_copy(again,(void*)(owner+capture_profile.inventory_offset),80) && !memcmp(inventory,again,80))value->readable|=bit*2;
    if(capture_copy(&status,(void*)(owner+capture_profile.status_offset),4))value->readable|=bit*4;
    if(capture_copy(&input_id,(void*)input,4))value->readable|=bit*8;
    if(after){value->status_after=status;value->input_after=input_id;}
    else {value->status_before=status;value->input_before=input_id;}
    if(after && (value->readable&32)) {
        int32_t index=(int32_t)value->return_value;uint32_t count=0;uintptr_t array=0,address;
        memcpy(&count,inventory+0x1c,4);
        if(index<0 || index>=4096 || count>4096)return;
        if((uint32_t)index<count)memcpy(&array,inventory+0x40,8);
        else {index-=(int32_t)count;memcpy(&array,inventory+0x30,8);}
        if(array<0x10000 || array>=0x800000000000ULL)return;
        address=array+(size_t)index*20;value->returned_entry_address=address;
        if(capture_copy(value->returned_entry,(void*)address,20) && capture_copy(again,(void*)(owner+capture_profile.inventory_offset),80) && !memcmp(inventory,again,80))value->returned_entry_readable=1;
    }
}
static void inventory_enter(const nr_raw_invocation *raw,const uint64_t *entry_stack) {
    nr_call_result value={0};uintptr_t rsp=(uintptr_t)entry_stack;tracked_thread *thread=current_tracking;
    while(thread && thread->depth && thread->pending[thread->depth-1].result.entry_rsp<=rsp) {
        nr_call_result abandoned=thread->pending[--thread->depth].result;abandoned.state=NR_CALL_ABANDONED;abandoned.reason=NR_REASON_STACK_UNWOUND;
        abandoned.return_ms=GetTickCount64();result_emit(&abandoned);InterlockedDecrement(&capture_pending);
    }
    if(!InterlockedCompareExchange(&capture_tracking,0,0))return;
    thread=tracking_thread();value.call_id=raw->ordinal;value.entry=*raw;value.entry_rsp=rsp;
    if(!thread){value.state=NR_CALL_DEPTH_OVERFLOW;value.reason=NR_REASON_TRACKING_FULL;result_emit(&value);return;}
    value.parent_id=thread->depth?thread->pending[thread->depth-1].result.call_id:0;value.depth=thread->depth;
    if(thread->depth==32){value.state=NR_CALL_DEPTH_OVERFLOW;value.reason=NR_REASON_TRACKING_FULL;result_emit(&value);return;}
    inventory_snapshot(&value,0);thread->pending[thread->depth++].result=value;InterlockedIncrement(&capture_pending);
}
void nr_return_callback(uint64_t result,const void *probe_stack) {
    DWORD error=GetLastError();uintptr_t entry=(uintptr_t)probe_stack+capture_profile.return_stack_delta;uint64_t caller=0;int found=-1;uint32_t i;
    nr_call_result value={0};tracked_thread *thread=current_tracking;InterlockedIncrement(&entered);
    if(thread && capture_copy(&caller,(void*)entry,8))for(i=thread->depth;i>0;i--)if(thread->pending[i-1].result.entry_rsp==entry && thread->pending[i-1].result.entry.stack[0]==caller){found=(int)i-1;break;}
    if(found>=0) {
        while(thread->depth>(uint32_t)found+1){value=thread->pending[--thread->depth].result;value.state=NR_CALL_ABANDONED;value.reason=NR_REASON_STACK_UNWOUND;value.return_ms=GetTickCount64();result_emit(&value);InterlockedDecrement(&capture_pending);}
        value=thread->pending[--thread->depth].result;value.state=NR_CALL_RETURNED;value.return_ms=GetTickCount64();value.return_value=result;
        inventory_snapshot(&value,1);result_emit(&value);InterlockedDecrement(&capture_pending);
    } else if(InterlockedCompareExchange(&capture_tracking,0,0)) {
        value.state=NR_CALL_ORPHAN_RETURN;value.entry_rsp=entry;value.return_ms=GetTickCount64();value.return_value=result;result_emit(&value);
    }
    InterlockedDecrement(&entered);SetLastError(error);
}
/* Original pushes/moves have no PC-relative operands. No generic instruction
 * relocation is attempted. A changed prologue is an unsupported executable. */
static const unsigned char supported[16]={0x48,0x89,0x5c,0x24,0x18,0x48,0x89,0x6c,0x24,0x20,0x56,0x57,0x41,0x54,0x41,0x56};
static const unsigned char inventory_prefix[16]={0x48,0x89,0x5c,0x24,0x10,0x48,0x89,0x74,0x24,0x18,0x48,0x89,0x7c,0x24,0x20,0x55};
static const unsigned char inventory_return[16]={0x49,0x8b,0x7b,0x48,0x49,0x8b,0xe3,0x41,0x5f,0x41,0x5e,0x41,0x5d,0x41,0x5c,0x5d};

/* All handles here belong to this process. Resolve before suspension; do not
 * allocate, acquire another lock or call the loader while peers are stopped. */
typedef LONG (NTAPI *get_next_thread_fn)(HANDLE,HANDLE,ACCESS_MASK,ULONG,ULONG,PHANDLE);
typedef LONG (NTAPI *thread_action_fn)(HANDLE,PULONG);
typedef LONG (NTAPI *thread_context_fn)(HANDLE,PCONTEXT);
typedef LONG (NTAPI *thread_wait_fn)(HANDLE,BOOLEAN,PLARGE_INTEGER);
typedef LONG (NTAPI *close_fn)(HANDLE);
typedef LONG (NTAPI *flush_fn)(HANDLE,PVOID,SIZE_T);
static get_next_thread_fn quiet_next;
static thread_action_fn quiet_suspend,quiet_resume;
static thread_context_fn quiet_context;
static thread_wait_fn quiet_wait;
static close_fn quiet_close;
static flush_fn quiet_flush;
static HANDLE quiet_handles[256];
static uint32_t quiet_count;
static uintptr_t own_base,own_end;
static int quiet_prepare(void) {
    HMODULE nt=GetModuleHandleW(L"ntdll.dll"),self;IMAGE_DOS_HEADER *dos;IMAGE_NT_HEADERS64 *pe;
    if(!nt)return 0;
    quiet_next=(get_next_thread_fn)(uintptr_t)GetProcAddress(nt,"NtGetNextThread");
    quiet_suspend=(thread_action_fn)(uintptr_t)GetProcAddress(nt,"NtSuspendThread");
    quiet_resume=(thread_action_fn)(uintptr_t)GetProcAddress(nt,"NtResumeThread");
    quiet_context=(thread_context_fn)(uintptr_t)GetProcAddress(nt,"NtGetContextThread");
    quiet_wait=(thread_wait_fn)(uintptr_t)GetProcAddress(nt,"NtWaitForSingleObject");
    quiet_close=(close_fn)(uintptr_t)GetProcAddress(nt,"NtClose");
    quiet_flush=(flush_fn)(uintptr_t)GetProcAddress(nt,"NtFlushInstructionCache");
    if(!quiet_next || !quiet_suspend || !quiet_resume || !quiet_context || !quiet_wait || !quiet_close || !quiet_flush)return 0;
    if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,(LPCWSTR)(uintptr_t)&quiet_prepare,&self))return 0;
    dos=(IMAGE_DOS_HEADER*)self;pe=(IMAGE_NT_HEADERS64*)((unsigned char*)self+dos->e_lfanew);
    own_base=(uintptr_t)self;own_end=own_base+pe->OptionalHeader.SizeOfImage;return 1;
}
/* Test this retained thread object, never an ID or an exit-code convention.
 * A zero timeout cannot block while peer threads are suspended. */
static int quiet_dead(HANDLE thread) {
    LARGE_INTEGER timeout;LONG status;timeout.QuadPart=0;status=quiet_wait(thread,FALSE,&timeout);
    return status==0?1:status==0x102?0:-1;
}
static int quiet_release(void) {
    int ok=1;
    while(quiet_count){HANDLE thread=quiet_handles[--quiet_count];
        if(quiet_dead(thread)!=1 && quiet_resume(thread,NULL)<0 && quiet_dead(thread)!=1)ok=0;
        quiet_close(thread);}
    return ok;
}
static int quiet_bad_ip(uintptr_t ip) {
    uint32_t i;
    if(shared_bad_ip(ip))return 1;
    if(lineage_memory && ip>=(uintptr_t)lineage_memory && ip<(uintptr_t)lineage_memory+lineage_memory_size)return 1;
    for(i=0;i<lineage_patch_count;i++)if((ip>=(uintptr_t)lineage_patches[i].address && ip<(uintptr_t)lineage_patches[i].address+lineage_patches[i].size) ||
       (ip>=(uintptr_t)lineage_patches[i].trampoline && ip<(uintptr_t)lineage_patches[i].trampoline+128))return 1;
    return (ip>=own_base && ip<own_end) || (ip>=(uintptr_t)site && ip<(uintptr_t)site+16) ||
        (return_site && ip>=(uintptr_t)return_site && ip<(uintptr_t)return_site+16) ||
        (nr_trampoline && ip>=(uintptr_t)nr_trampoline && ip<(uintptr_t)nr_trampoline+32) ||
        (nr_return_trampoline && ip>=(uintptr_t)nr_return_trampoline && ip<(uintptr_t)nr_return_trampoline+32);
}
/* Caller holds hook_lock. Stable repeated enumeration closes the creation
 * window while peer threads cannot spawn peers. A bound/error rejects patch. */
static int quiet_begin(void) {
    DWORD ids[256],self=GetCurrentThreadId();uint32_t pass,i;int ok=0;
    quiet_count=0;capture_status.quiet_attempts++;
    for(pass=0;pass<4;pass++) {
        HANDLE previous=NULL;uint32_t added=0;int complete=0;
        for(;;) {
            HANDLE next=NULL;int dead;LONG status=quiet_next(GetCurrentProcess(),previous,SYNCHRONIZE|THREAD_SUSPEND_RESUME|THREAD_GET_CONTEXT|THREAD_QUERY_LIMITED_INFORMATION,0,0,&next);
            if(previous)quiet_close(previous);previous=NULL;
            if((ULONG)status==0x8000001aUL){complete=1;break;}
            if(status<0 || !next)break;
            previous=next;
            dead=quiet_dead(next);if(dead==1)continue;if(dead<0)break;
            {DWORD id=GetThreadId(next);int known=id==self;
             if(!id)break;
             for(i=0;i<quiet_count;i++)if(ids[i]==id){dead=quiet_dead(quiet_handles[i]);if(dead<0){known=-1;break;}if(!dead){known=1;break;}}
             if(known<0)break;
             if(!known) {
                HANDLE held=NULL;
                if(quiet_count==256 || !DuplicateHandle(GetCurrentProcess(),next,GetCurrentProcess(),&held,0,FALSE,DUPLICATE_SAME_ACCESS))break;
                if(quiet_suspend(held,NULL)<0){dead=quiet_dead(held);quiet_close(held);if(dead==1)continue;break;}
                ids[quiet_count]=id;quiet_handles[quiet_count++]=held;added++;
             }}
        }
        if(previous)quiet_close(previous);
        if(!complete)break;
        if(!added){ok=1;break;}
    }
    if(ok && (InterlockedCompareExchange(&nr_thunk_active,0,0) || InterlockedCompareExchange(&entered,0,0)))ok=0;
    for(i=0;ok && i<quiet_count;i++) {
        int dead=quiet_dead(quiet_handles[i]);if(dead==1)continue;if(dead<0){ok=0;break;}
        CONTEXT context;memset(&context,0,sizeof(context));context.ContextFlags=CONTEXT_CONTROL;
        if(quiet_context(quiet_handles[i],&context)<0){if(quiet_dead(quiet_handles[i])!=1)ok=0;}
        else if(quiet_bad_ip((uintptr_t)context.Rip))ok=0;
    }
    if(!ok){capture_status.quiet_rejections++;if(!quiet_release())return -1;return 0;}return 1;
}
typedef struct code_pages {void *address[32];DWORD protection[32];uint32_t count;} code_pages;
static int pages_restore(code_pages *pages) {
    int ok=1;DWORD unused;while(pages->count){uint32_t i=--pages->count;if(!VirtualProtect(pages->address[i],4096,pages->protection[i],&unused))ok=0;}return ok;
}
static int pages_prepare(code_pages *pages) {
    unsigned char *locations[2]={site,return_site};uint32_t n,i,j;memset(pages,0,sizeof(*pages));
    for(n=0;n<2;n++)for(j=0;j<2;j++) {
        uintptr_t page=((uintptr_t)locations[n]+(j?15:0))&~(uintptr_t)4095;int exists=0;
        for(i=0;i<pages->count;i++)if(pages->address[i]==(void*)page)exists=1;
        if(exists)continue;i=pages->count;
        if(!VirtualProtect((void*)page,4096,PAGE_EXECUTE_READWRITE,&pages->protection[i])){(void)pages_restore(pages);return 0;}
        pages->address[i]=(void*)page;pages->count++;
    }return 1;
}

static void jump_to(unsigned char *out,void *destination) {
    memset(out,0x90,16);out[0]=0xff;out[1]=0x25;memset(out+2,0,4);memcpy(out+6,&destination,8);
}
static int code_replace(unsigned char *where,const unsigned char *before,const unsigned char *after) {
    DWORD old,unused;
    if(memcmp(where,before,16) || !VirtualProtect(where,16,PAGE_EXECUTE_READWRITE,&old)) return 0;
    memcpy(where,after,16);FlushInstructionCache(GetCurrentProcess(),where,16);
    if(!VirtualProtect(where,16,old,&unused)) return 0;
    return !memcmp(where,after,16);
}
/* Called by the preserving assembly thunk on the game's original thread. It
 * records the actual invocation without interpreting handle/slot as identity.
 * An admitted controller may drain one already-persisted operation per entry. */
void nr_entry_callback(void *controller,uint64_t slot,uint64_t handle,uint64_t flag,const uint64_t *entry_stack) {
    DWORD error=GetLastError();nr_entry_observation observed={0};uintptr_t header[3]={0};int dispatch=0;
    nr_raw_invocation raw={0};
    InterlockedIncrement(&entered);
    raw.monotonic_ms=GetTickCount64();raw.thread=GetCurrentThreadId();raw.kind=hook_kind;
    raw.args[0]=(uint64_t)(uintptr_t)controller;raw.args[1]=slot;raw.args[2]=handle;raw.args[3]=flag;
    __try {memcpy(raw.stack,entry_stack,sizeof(raw.stack));raw.stack_readable=1;}
    __except(EXCEPTION_EXECUTE_HANDLER) {memset(raw.stack,0,sizeof(raw.stack));raw.stack_readable=0;}
    observed.monotonic_ms=GetTickCount64();observed.controller=(uint64_t)(uintptr_t)controller;
    observed.thread=GetCurrentThreadId();observed.slot=(uint32_t)slot;observed.item_handle=(uint32_t)handle;observed.flag=(uint32_t)flag&255;
    __try { if(hook_kind==1){memcpy(header,controller,sizeof(header));observed.actor=header[1];observed.container=header[2];observed.readable=1;} }
    __except(EXCEPTION_EXECUTE_HANDLER) { observed.readable=0; }
    AcquireSRWLockExclusive(&hook_lock);
    raw.ordinal=++raw_ordinal;raw_ring[(raw_ordinal-1)%256]=raw;
    if(hook_kind==1){observed.ordinal=++ordinal;ring[(ordinal-1)%256]=observed;}
    dispatch=hook_kind==1 && armed_controller==controller && armed_thread==observed.thread;
    if(armed_controller==controller && armed_thread!=observed.thread) { armed_controller=NULL;armed_thread=0; }
    ReleaseSRWLockExclusive(&hook_lock);
    if(hook_kind==2 && return_site)inventory_enter(&raw,entry_stack);
    if(dispatch && observed.monotonic_ms>=run_start) (void)nr_on_phase(observed.monotonic_ms-run_start);
    InterlockedDecrement(&entered);SetLastError(error);
}
NR_API int nr_hook_install(void *module,uint32_t rva,const unsigned char expected[16],int quiesced) {
    unsigned char *trampoline;DWORD old;HMODULE pin;
    uint32_t kind;
    if(!module || !expected || !quiesced)return NR_UNSUPPORTED;
    kind=!memcmp(expected,supported,16)?1:!memcmp(expected,inventory_prefix,16)?2:0;
    if(!kind)return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&hook_lock);
    if(installed) { ReleaseSRWLockExclusive(&hook_lock);return NR_STALE; }
    lineage_active=0;lineage_patch_count=0;
    site=(unsigned char*)module+rva;return_site=NULL;
    __try { if(memcmp(site,expected,16)) { ReleaseSRWLockExclusive(&hook_lock);return NR_UNSUPPORTED; } }
    __except(EXCEPTION_EXECUTE_HANDLER) { ReleaseSRWLockExclusive(&hook_lock);return NR_UNSUPPORTED; }
    trampoline=VirtualAlloc(NULL,32,MEM_COMMIT|MEM_RESERVE,PAGE_READWRITE);
    if(!trampoline) { ReleaseSRWLockExclusive(&hook_lock);return NR_FAILED; }
    memcpy(original,expected,16);memcpy(trampoline,original,16);jump_to(trampoline+16,site+16);
    if(!VirtualProtect(trampoline,32,PAGE_EXECUTE_READ,&old)) { VirtualFree(trampoline,0,MEM_RELEASE);ReleaseSRWLockExclusive(&hook_lock);return NR_FAILED; }
    FlushInstructionCache(GetCurrentProcess(),trampoline,32);
    if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_PIN,
                         (LPCWSTR)(uintptr_t)&nr_entry_callback,&pin)) {
        VirtualFree(trampoline,0,MEM_RELEASE);ReleaseSRWLockExclusive(&hook_lock);return NR_FAILED;
    }
    nr_trampoline=trampoline;hook_kind=kind;jump_to(redirect,(void*)(uintptr_t)&nr_entry_thunk);
    if(!code_replace(site,original,redirect)) {
        /* The exact redirect may already be present after protection failure.
         * Retain executable memory and pin rather than dangling a live jump. */
        installed=!memcmp(site,redirect,16);ReleaseSRWLockExclusive(&hook_lock);return NR_UNCERTAIN;
    }
    installed=1;ReleaseSRWLockExclusive(&hook_lock);return NR_PENDING;
}
NR_API uint32_t nr_hook_read(nr_entry_observation *out,uint32_t capacity,uint64_t after) {
    uint64_t first,i;uint32_t count=0;
    if(!out || !capacity || capacity>256) return 0;
    AcquireSRWLockShared(&hook_lock);
    first=ordinal>256?ordinal-255:1;if(after>=first) first=after+1;
    for(i=first;i<=ordinal && count<capacity;i++) out[count++]=ring[(i-1)%256];
    ReleaseSRWLockShared(&hook_lock);return count;
}
NR_API int nr_hook_arm(void *controller,uint32_t thread,uint32_t proofs,uint64_t started) {
    uint64_t i,first;int found=0;
    if(hook_kind!=1 || !controller || !thread || proofs!=NR_REQUIRED_PROOFS || started>GetTickCount64()) return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&hook_lock);first=ordinal>256?ordinal-255:1;
    for(i=first;i<=ordinal;i++) if(ring[(i-1)%256].controller==(uint64_t)(uintptr_t)controller &&
        ring[(i-1)%256].thread==thread && ring[(i-1)%256].readable) { found=1;break; }
    if(installed && found) { armed_controller=controller;armed_thread=thread;run_start=started; }
    ReleaseSRWLockExclusive(&hook_lock);return found?NR_PENDING:NR_UNSUPPORTED;
}
NR_API uint32_t nr_hook_invocations(nr_raw_invocation *out,uint32_t capacity,uint64_t after) {
    uint64_t first,i;uint32_t count=0;
    if(!out || !capacity || capacity>256)return 0;
    AcquireSRWLockShared(&hook_lock);first=raw_ordinal>256?raw_ordinal-255:1;if(after>=first)first=after+1;
    for(i=first;i<=raw_ordinal && count<capacity;i++)out[count++]=raw_ring[(i-1)%256];
    ReleaseSRWLockShared(&hook_lock);return count;
}
NR_API int nr_hook_disarm(void) {
    AcquireSRWLockExclusive(&hook_lock);armed_controller=NULL;armed_thread=0;ReleaseSRWLockExclusive(&hook_lock);return NR_APPLIED;
}
NR_API int nr_hook_remove(int quiesced) {
    int ok;
    if(return_site)return NR_UNSUPPORTED; /* Paired capture uses its drain path. */
    if(!quiesced || InterlockedCompareExchange(&entered,0,0)) return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&hook_lock);armed_controller=NULL;armed_thread=0;
    if(!installed) { ReleaseSRWLockExclusive(&hook_lock);return NR_APPLIED; }
    ok=code_replace(site,redirect,original);if(ok) installed=0;
    /* Trampoline and DLL stay pinned for process lifetime; no unload races. */
    ReleaseSRWLockExclusive(&hook_lock);return ok?NR_APPLIED:NR_UNCERTAIN;
}

static int paired_prepare(void *module,const nr_capture_profile *profile) {
    unsigned char *trampoline;DWORD old;HMODULE pin;
    if(installed || InterlockedCompareExchange(&capture_pending,0,0) || InterlockedCompareExchange(&nr_thunk_active,0,0))return NR_STALE;
    lineage_active=0;lineage_patch_count=0;
    if(!module || !profile || profile->abi!=1 || profile->return_stack_delta!=0xb8 ||
       profile->inventory_offset!=0x1c8 || profile->status_offset!=0x304 || profile->owner_raw_offset!=0x2e0 ||
       profile->return_rva<profile->entry_rva+16 || profile->function_end_rva<profile->return_rva+17 ||
       profile->function_end_rva>profile->return_rva+32 || memcmp(profile->entry_prefix,inventory_prefix,16) ||
       memcmp(profile->return_prefix,inventory_return,16))return NR_UNSUPPORTED;
    site=(unsigned char*)module+profile->entry_rva;return_site=(unsigned char*)module+profile->return_rva;
    __try {if(memcmp(site,profile->entry_prefix,16) || memcmp(return_site,profile->return_prefix,16) || return_site[16]!=0xc3)return NR_UNSUPPORTED;}
    __except(EXCEPTION_EXECUTE_HANDLER){return NR_UNSUPPORTED;}
    trampoline=VirtualAlloc(NULL,64,MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE);if(!trampoline)return NR_FAILED;
    memcpy(original,site,16);memcpy(return_original,return_site,16);
    memcpy(trampoline,original,16);jump_to(trampoline+16,site+16);
    memcpy(trampoline+32,return_original,16);jump_to(trampoline+48,return_site+16);
    if(!VirtualProtect(trampoline,64,PAGE_EXECUTE_READ,&old)){VirtualFree(trampoline,0,MEM_RELEASE);return NR_FAILED;}
    FlushInstructionCache(GetCurrentProcess(),trampoline,64);
    if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_PIN,(LPCWSTR)(uintptr_t)&nr_entry_callback,&pin)) {
        VirtualFree(trampoline,0,MEM_RELEASE);return NR_FAILED;
    }
    nr_trampoline=trampoline;nr_return_trampoline=trampoline+32;capture_profile=*profile;hook_kind=2;
    jump_to(redirect,(void*)(uintptr_t)&nr_entry_thunk);jump_to(return_redirect,(void*)(uintptr_t)&nr_return_thunk);
    capture_status.abi=1;capture_status.error=0;
    InterlockedExchange(&capture_stop_requested,0);InterlockedExchange(&capture_tracking,0);return NR_PENDING;
}
static int paired_replace(int adding,int managed) {
    code_pages pages;int quiet=1,ok,protected_ok,resumed_ok=1;unsigned char *before=adding?original:redirect,*after=adding?redirect:original;
    unsigned char *return_before=adding?return_original:return_redirect,*return_after=adding?return_redirect:return_original;
    if(!pages_prepare(&pages))return NR_FAILED;
    if(managed)quiet=quiet_begin();
    if(quiet!=1){protected_ok=pages_restore(&pages);return quiet<0 || !protected_ok?NR_UNCERTAIN:NR_FULL;}
    ok=!memcmp(site,before,16) && !memcmp(return_site,return_before,16);
    if(ok) {
        memcpy(site,after,16);memcpy(return_site,return_after,16);
        ok=managed?(quiet_flush(GetCurrentProcess(),site,16)>=0 && quiet_flush(GetCurrentProcess(),return_site,16)>=0):
            (FlushInstructionCache(GetCurrentProcess(),site,16) && FlushInstructionCache(GetCurrentProcess(),return_site,16));
        installed=adding;
    }
    if(managed)resumed_ok=quiet_release();
    protected_ok=pages_restore(&pages);
    return ok && protected_ok && resumed_ok?(adding?NR_PENDING:NR_APPLIED):NR_UNCERTAIN;
}
static int capture_install(void *module,const nr_capture_profile *profile,int managed) {
    int result;
    if(managed && !quiet_prepare())return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&hook_lock);
    result=paired_prepare(module,profile);
    if(result==NR_PENDING) {
        result=paired_replace(1,managed);
        if(result==NR_PENDING){InterlockedExchange(&capture_tracking,1);capture_status.state=NR_CAPTURE_RUNNING;}
        else {capture_status.state=NR_CAPTURE_ERROR;capture_status.error=(uint32_t)result;}
    }
    ReleaseSRWLockExclusive(&hook_lock);return result;
}
NR_API int nr_hook_capture_install(void *module,const nr_capture_profile *profile,int quiesced) {
    return quiesced?capture_install(module,profile,0):NR_UNSUPPORTED;
}
NR_API int nr_hook_capture_start(void *module,const nr_capture_profile *profile) {return capture_install(module,profile,1);}
NR_API int nr_hook_capture_request_stop(void) {
    InterlockedExchange(&capture_stop_requested,1);InterlockedExchange(&capture_tracking,0);
    nr_creation_end();
    nr_transfer_begin(NULL,0);
    nr_pickup_observation_begin(NULL,0);
    nr_effect_probe_end();
    nr_lifecycle_stop();
    AcquireSRWLockExclusive(&hook_lock);
    if(installed && return_site)capture_status.state=NR_CAPTURE_STOPPING;
    else if(capture_status.state!=NR_CAPTURE_ERROR)capture_status.state=NR_CAPTURE_STOPPED;
    ReleaseSRWLockExclusive(&hook_lock);return NR_PENDING;
}
NR_API int nr_hook_capture_poll_stop(void) {
    int result;
    if(!InterlockedCompareExchange(&capture_stop_requested,0,0))return NR_UNSUPPORTED;
    if(!quiet_prepare())return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&hook_lock);
    if(!installed || !return_site){result=capture_status.state==NR_CAPTURE_ERROR?NR_UNCERTAIN:NR_APPLIED;ReleaseSRWLockExclusive(&hook_lock);return result;}
    reap_dead_locked();
    if(InterlockedCompareExchange(&capture_pending,0,0)){ReleaseSRWLockExclusive(&hook_lock);return NR_PENDING;}
    result=lineage_active?lineage_replace(0):paired_replace(0,1);
    if(result==NR_APPLIED)capture_status.state=NR_CAPTURE_STOPPED;
    else if(result==NR_FULL)result=NR_PENDING;
    else {capture_status.state=NR_CAPTURE_ERROR;capture_status.error=(uint32_t)result;}
    ReleaseSRWLockExclusive(&hook_lock);return result;
}
NR_API int nr_hook_capture_status(nr_capture_status *out) {
    if(!out)return NR_UNSUPPORTED;
    AcquireSRWLockShared(&hook_lock);*out=capture_status;out->abi=1;out->installed=(uint32_t)installed;
    out->tracking=(uint32_t)InterlockedCompareExchange(&capture_tracking,0,0);out->pending=(uint32_t)InterlockedCompareExchange(&capture_pending,0,0);
    {uint64_t n=lineage_active?lineage_sequence:result_sequence;
     out->completed_sequence=n;out->next_call_id=raw_ordinal+1;out->first_sequence=n>1024?n-1023:(n?1:0);out->last_sequence=n;}
    ReleaseSRWLockShared(&hook_lock);return NR_APPLIED;
}
NR_API uint32_t nr_hook_results(nr_call_result *out,uint32_t capacity,uint64_t after) {
    uint64_t first,i;uint32_t count=0;if(!out || !capacity || capacity>128)return 0;
    AcquireSRWLockShared(&hook_lock);first=result_sequence>1024?result_sequence-1023:1;if(after>=first){if(after==UINT64_MAX){ReleaseSRWLockShared(&hook_lock);return 0;}first=after+1;}
    for(i=first;i<=result_sequence && count<capacity;i++)out[count++]=result_ring[(i-1)%1024];
    ReleaseSRWLockShared(&hook_lock);return count;
}

#include "lineage_capture.inc"
