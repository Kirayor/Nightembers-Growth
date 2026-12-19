#ifndef NR_NATIVE_HOOK_H
#define NR_NATIVE_HOOK_H
#include "runtime_gate.h"
typedef struct nr_entry_observation {
    uint64_t ordinal, monotonic_ms, controller, actor, container;
    uint32_t thread, slot, item_handle, flag, readable;
} nr_entry_observation;
/* Raw invocation evidence: full-width argument registers and original stack.
 * kind 1=controller entry, 2=inventory-add entry. Never a success receipt. */
typedef struct nr_raw_invocation {
    uint64_t ordinal,monotonic_ms;uint32_t thread,kind,stack_readable,reserved;
    uint64_t args[4],stack[8];
} nr_raw_invocation;
typedef struct nr_capture_profile {
    uint32_t abi,entry_rva,return_rva,function_end_rva,return_stack_delta,inventory_offset,status_offset,owner_raw_offset;
    unsigned char entry_prefix[16],return_prefix[16];
} nr_capture_profile;
enum nr_capture_state {NR_CAPTURE_OFF=0,NR_CAPTURE_RUNNING=1,NR_CAPTURE_STOPPING=2,NR_CAPTURE_STOPPED=3,NR_CAPTURE_ERROR=4};
enum nr_result_state {NR_CALL_RETURNED=1,NR_CALL_ORPHAN_RETURN=2,NR_CALL_DEPTH_OVERFLOW=3,NR_CALL_ABANDONED=4};
enum nr_result_reason {NR_REASON_NONE=0,NR_REASON_STACK_UNWOUND=1,NR_REASON_THREAD_EXITED=2,NR_REASON_TRACKING_FULL=3};
typedef struct nr_call_result {
    uint64_t sequence,call_id,parent_id,return_ms,return_value,entry_rsp;
    nr_raw_invocation entry;
    uint32_t state,readable,depth,reason;
    uint32_t input_before,input_after,status_before,status_after;
    unsigned char owner_before[64],owner_after[64],inventory_before[80],inventory_after[80];
    uint64_t returned_entry_address;unsigned char returned_entry[20];uint32_t returned_entry_readable;
} nr_call_result;
typedef struct nr_capture_status {
    uint32_t abi,state,error,installed,tracking,pending,orphaned,dropped,abandoned,depth_overflow,quiet_attempts,quiet_rejections;
    uint64_t completed_sequence,next_call_id,first_sequence,last_sequence;
} nr_capture_status;
/* Paired entry/common-return capture. The low-level quiesced API is retained
 * for synthetic hosts; the managed API obtains its own current-process stop. */
NR_API int nr_hook_capture_install(void *module,const nr_capture_profile*,int threads_quiesced);
/* Optional reward owner must finish its pristine-image guards before capture. */
NR_API int nr_reward_owner_ready(void *module_base);
/* Read-only location of a refused capture signature; zero means another guard. */
NR_API uint32_t nr_hook_capture_refused_rva(void);
NR_API int nr_hook_capture_start(void *module,const nr_capture_profile*);
NR_API int nr_hook_capture_request_stop(void);
NR_API int nr_hook_capture_poll_stop(void);
NR_API int nr_hook_capture_status(nr_capture_status*);
NR_API uint32_t nr_hook_results(nr_call_result*,uint32_t capacity,uint64_t after_sequence);
/* Two exact inspected prologues: controller and capture-only inventory add.
 * Install requires host-owned quiescence; nothing installs on DLL load. */
NR_API int nr_hook_install(void *module_base, uint32_t rva, const unsigned char expected[16], int threads_quiesced);
NR_API uint32_t nr_hook_read(nr_entry_observation *out, uint32_t capacity, uint64_t after_ordinal);
NR_API uint32_t nr_hook_invocations(nr_raw_invocation *out,uint32_t capacity,uint64_t after_ordinal);
/* Actual observations first; arming is separate and requires all host proofs.
 * No actor/domain identity is assigned by this ephemeral capture. */
NR_API int nr_hook_arm(void *controller, uint32_t thread, uint32_t proofs, uint64_t run_started_uptime_ms);
NR_API int nr_hook_disarm(void);
NR_API int nr_hook_remove(int threads_quiesced);
#endif
