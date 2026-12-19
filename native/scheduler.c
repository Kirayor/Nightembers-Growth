#define NR_BUILD
#include "scheduler.h"
#include <windows.h>
#include <string.h>

typedef struct resident_task { void **vtable;uintptr_t allocator; } resident_task;
typedef unsigned char (*register_fn)(void*,uint32_t,void*);
typedef void *(*runtime_class_fn)(void*);
static SRWLOCK phase_lock=SRWLOCK_INIT;
static nr_scheduler_observation observation;
static nr_scheduler_diagnostic diagnostic;
static nr_scheduler_profile profile;
static resident_task task;
static void *vtable[3];
static runtime_class_fn native_class;
static nr_phase_callback phase_callback;
/* NR FECC50 indexes manager[phase + 1]; FED0C0 queues its +0x54
 * runtime token. FEDE50 obtains that token from name registration (27D8560).
 * It is not the static CSTaskGroupIndex and must not be masked into one. */
static void *registered_module,*registered_manager,*registered_group;
static uint32_t runtime_group;
static uint64_t run_start;
static int attempted,stopping;
static __declspec(thread) int admitted_callback;
static __declspec(thread) int observed_callback;

/* FEC580 overwrites incoming RCX. Both its normal and lazy-init paths load
 * the registration manager from the same RIP-relative global. Reject a
 * caller's different singleton even when its phase slot is non-null. */
static int registration_manager_matches(const unsigned char *base,const nr_scheduler_profile *input) {
    static const uint32_t offsets[2]={0x19,0x4c};unsigned int i;int32_t displacement;int64_t target;
    for(i=0;i<2;i++) {
        const unsigned char *load=base+input->register_rva+offsets[i];
        if(memcmp(load,"\x48\x8b\x0d",3))return 0;
        memcpy(&displacement,load+3,4);
        target=(int64_t)input->register_rva+offsets[i]+7+displacement;
        if(target!=input->global_rva)return 0;
    }
    return 1;
}

static int registered_group_current(void) {
    void *manager=NULL,*group=NULL;uint32_t token=0;
    __try {
        memcpy(&manager,(unsigned char*)registered_module+profile.global_rva,8);
        if(manager!=registered_manager)return 0;
        memcpy(&group,(unsigned char*)registered_manager+8+(size_t)profile.phase_id*8,8);
        if(group!=registered_group)return 0;
        memcpy(&token,(unsigned char*)group+0x54,4);
    } __except(EXCEPTION_EXECUTE_HANDLER) {return 0;}
    return token==runtime_group;
}
static void *get_class(void *self) {return native_class?native_class(self):NULL;}
static void destructor(void *self) {(void)self;AcquireSRWLockExclusive(&phase_lock);observation.canceled=1;ReleaseSRWLockExclusive(&phase_lock);}
static void execute(void *self,const void *data) {
    uint32_t thread=GetCurrentThreadId(),group=UINT32_MAX;uint64_t stamp=GetTickCount64();unsigned char bytes[48]={0};int dispatch=0,observe=0,stop=0;
    (void)self;
    __try {memcpy(bytes,data,sizeof(bytes));memcpy(&group,bytes+profile.data_group_offset,4);}
    __except(EXCEPTION_EXECUTE_HANDLER) {group=UINT32_MAX;}
    AcquireSRWLockExclusive(&phase_lock);
    if(observation.canceled){ReleaseSRWLockExclusive(&phase_lock);return;}
    if(!observation.invocations){observation.first_uptime_ms=stamp;observation.thread=thread;}
    if(observation.thread!=thread){observation.thread_changes++;observation.admitted=0;}
    observation.invocations++;observation.last_uptime_ms=stamp;observation.observed_group=group;
    observation.group_matches=(group==runtime_group && registered_group_current());
    if(!observation.group_matches)observation.admitted=0;
    memcpy(observation.task_data,bytes,sizeof(bytes));
    dispatch=observation.admitted && observation.group_matches && !observation.thread_changes;
    observe=observation.group_matches && !observation.thread_changes;
    stop=stopping;ReleaseSRWLockExclusive(&phase_lock);
    if(stop) {
        if(!nr_capabilities() || nr_shutdown_on_phase()==NR_APPLIED) {
            AcquireSRWLockExclusive(&phase_lock);observation.canceled=1;observation.admitted=0;ReleaseSRWLockExclusive(&phase_lock);
        }
        return;
    }
    /* The callback observes only until independently admitted. A frequent call
     * count does not prove graph exclusion or semantic field ownership. */
    if(phase_callback) {
        admitted_callback=dispatch;
        observed_callback=observe;
        __try {phase_callback(stamp>=run_start?stamp-run_start:0,thread,group);}
        __finally {admitted_callback=observed_callback=0;}
    }
    AcquireSRWLockShared(&phase_lock);
    dispatch=dispatch && observation.admitted && !observation.canceled && observation.group_matches && !observation.thread_changes;
    ReleaseSRWLockShared(&phase_lock);
    /* The queue executes inside this same registered task, after rechecking
     * admission. Preserve observed-phase provenance through its operation. */
    if(dispatch && observe && stamp>=run_start){
        int previous=observed_callback;
        observed_callback=observe;
        __try {(void)nr_on_phase(stamp-run_start);}
        __finally {observed_callback=previous;}
    }
}
NR_API int nr_scheduler_register(void *module,const nr_scheduler_profile *input,nr_phase_callback callback) {
    unsigned char *base=module;void *manager=NULL,*name=NULL,*runtime=NULL;uint32_t group,token=0;register_fn reg;HMODULE pinned;unsigned char result;
    int status=NR_PENDING;
    AcquireSRWLockExclusive(&phase_lock);
    diagnostic.abi=1;diagnostic.polls++;diagnostic.last_ms=GetTickCount64();if(!diagnostic.first_ms)diagnostic.first_ms=diagnostic.last_ms;
    if(attempted){diagnostic.last_result=NR_STALE;ReleaseSRWLockExclusive(&phase_lock);return NR_STALE;}
    if(!base || !input || input->abi!=1 || input->phase_id>155 || input->data_group_offset>44 || !input->register_rva || !input->phase_record_rva) {diagnostic.reason=NR_SCHED_INVALID;status=NR_UNSUPPORTED;goto waiting;}
    diagnostic.phase=input->phase_id;diagnostic.record_phase=diagnostic.name_matches=diagnostic.manager_present=diagnostic.runtime_present=diagnostic.runtime_token=0;
    __try {
        if(memcmp(base+input->register_rva,input->register_prefix,16) || memcmp(base+input->get_class_rva,input->class_prefix,16) || !registration_manager_matches(base,input)) {diagnostic.reason=NR_SCHED_CODE_MISMATCH;status=NR_UNSUPPORTED;goto waiting;}
        memcpy(&group,base+input->phase_record_rva,4);memcpy(&name,base+input->phase_record_rva+8,8);memcpy(&manager,base+input->global_rva,8);
        diagnostic.record_phase=group;diagnostic.name_matches=name==base+input->phase_name_rva;diagnostic.manager_present=manager!=NULL;
        if(group!=input->phase_id || !diagnostic.name_matches) {diagnostic.reason=NR_SCHED_WAIT_METADATA;goto waiting;}
        if(!manager) {diagnostic.reason=NR_SCHED_WAIT_MANAGER;goto waiting;}
        memcpy(&runtime,(unsigned char*)manager+8+(size_t)input->phase_id*8,8);
        diagnostic.runtime_present=runtime!=NULL;if(!runtime){diagnostic.reason=NR_SCHED_WAIT_RUNTIME;goto waiting;}
        memcpy(&token,(unsigned char*)runtime+0x54,4);
        diagnostic.runtime_token=token;if(!token){diagnostic.reason=NR_SCHED_WAIT_TOKEN;goto waiting;}
    } __except(EXCEPTION_EXECUTE_HANDLER) {diagnostic.reason=NR_SCHED_EXCEPTION;status=NR_UNSUPPORTED;goto waiting;}
    if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_PIN,(LPCWSTR)(uintptr_t)&execute,&pinned)) {diagnostic.reason=NR_SCHED_EXCEPTION;status=NR_FAILED;goto waiting;}
    profile=*input;registered_module=module;registered_manager=manager;registered_group=runtime;runtime_group=token;
    native_class=(runtime_class_fn)(base+input->get_class_rva);phase_callback=callback;run_start=GetTickCount64();
    vtable[0]=(void*)(uintptr_t)&get_class;vtable[1]=(void*)(uintptr_t)&destructor;vtable[2]=(void*)(uintptr_t)&execute;task.vtable=vtable;
    observation.phase=input->phase_id;attempted=1;diagnostic.reason=NR_SCHED_REGISTERING;ReleaseSRWLockExclusive(&phase_lock);
    reg=(register_fn)(base+input->register_rva);
    __try {result=reg(manager,input->phase_id,&task);}
    __except(EXCEPTION_EXECUTE_HANDLER) {AcquireSRWLockExclusive(&phase_lock);observation.error=GetExceptionCode();observation.canceled=1;diagnostic.reason=NR_SCHED_EXCEPTION;diagnostic.last_result=NR_UNCERTAIN;ReleaseSRWLockExclusive(&phase_lock);return NR_UNCERTAIN;}
    AcquireSRWLockExclusive(&phase_lock);
    if(!result){observation.error=1;observation.canceled=1;diagnostic.reason=NR_SCHED_REFUSED;status=NR_FAILED;}
    else {diagnostic.accepted=1;diagnostic.reason=NR_SCHED_ACCEPTED;}
waiting:diagnostic.last_result=(uint32_t)status;ReleaseSRWLockExclusive(&phase_lock);return status;
}
NR_API int nr_scheduler_diagnose(nr_scheduler_diagnostic *out) {
    if(!out)return NR_UNSUPPORTED;AcquireSRWLockShared(&phase_lock);*out=diagnostic;out->abi=1;
    if(out->accepted && observation.invocations)out->reason=observation.group_matches && !observation.thread_changes?NR_SCHED_CALLBACK_ACTIVE:NR_SCHED_CALLBACK_INVALID;
    ReleaseSRWLockShared(&phase_lock);return NR_APPLIED;
}
NR_API int nr_scheduler_revoke(void) {
    AcquireSRWLockExclusive(&phase_lock);observation.admitted=0;ReleaseSRWLockExclusive(&phase_lock);return NR_APPLIED;
}
NR_API int nr_scheduler_admit(uint32_t thread,uint32_t proofs,uint64_t start) {
    int result=NR_UNSUPPORTED;AcquireSRWLockExclusive(&phase_lock);
    if(proofs==NR_REQUIRED_PROOFS && observation.invocations>=3 && observation.group_matches && !observation.thread_changes &&
       observation.thread==thread && !observation.canceled && start<=GetTickCount64()) {run_start=start;observation.admitted=1;result=NR_PENDING;}
    ReleaseSRWLockExclusive(&phase_lock);return result;
}
NR_API int nr_scheduler_read(nr_scheduler_observation *out) {if(!out)return NR_UNSUPPORTED;AcquireSRWLockShared(&phase_lock);*out=observation;ReleaseSRWLockShared(&phase_lock);return NR_APPLIED;}
NR_API int nr_scheduler_on_admitted_phase(void) {return admitted_callback;}
NR_API int nr_scheduler_on_observed_phase(void) {return observed_callback;}
NR_API int nr_scheduler_request_stop(void) {AcquireSRWLockExclusive(&phase_lock);stopping=1;ReleaseSRWLockExclusive(&phase_lock);return NR_PENDING;}
