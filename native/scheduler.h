#ifndef NR_SCHEDULER_H
#define NR_SCHEDULER_H
#include "runtime_gate.h"
typedef struct nr_scheduler_profile {
    uint32_t abi,register_rva,global_rva,phase_id,phase_record_rva,phase_name_rva,get_class_rva,data_group_offset;
    unsigned char register_prefix[16],class_prefix[16];
} nr_scheduler_profile;
typedef struct nr_scheduler_observation {
    uint64_t invocations,first_uptime_ms,last_uptime_ms;
    uint32_t thread,phase,observed_group,group_matches,thread_changes,admitted,canceled,error;
    unsigned char task_data[48];
} nr_scheduler_observation;
typedef void (*nr_phase_callback)(uint64_t run_ms,uint32_t thread,uint32_t group);
enum nr_scheduler_reason {NR_SCHED_NONE,NR_SCHED_INVALID,NR_SCHED_CODE_MISMATCH,NR_SCHED_WAIT_METADATA,NR_SCHED_WAIT_MANAGER,
    NR_SCHED_WAIT_RUNTIME,NR_SCHED_WAIT_TOKEN,NR_SCHED_REGISTERING,NR_SCHED_ACCEPTED,NR_SCHED_REFUSED,NR_SCHED_EXCEPTION,
    NR_SCHED_CALLBACK_ACTIVE,NR_SCHED_CALLBACK_INVALID};
typedef struct nr_scheduler_diagnostic {
    uint32_t abi,reason,accepted,last_result;
    uint64_t polls,first_ms,last_ms;
    uint32_t phase,record_phase,name_matches,manager_present,runtime_present,runtime_token;
} nr_scheduler_diagnostic;
NR_API int nr_scheduler_register(void *base,const nr_scheduler_profile*,nr_phase_callback);
NR_API int nr_scheduler_admit(uint32_t thread,uint32_t proofs,uint64_t run_start_uptime);
/* Revoke this producer's write lane; keep read-only recurring observations. */
NR_API int nr_scheduler_revoke(void);
NR_API int nr_scheduler_read(nr_scheduler_observation*);
NR_API int nr_scheduler_diagnose(nr_scheduler_diagnostic*);
/* True only while this thread is inside an actually admitted task callback. */
NR_API int nr_scheduler_on_admitted_phase(void);
/* Read-only provenance: inside this registered callback, exact current group
 * token and stable callback thread. This never admits engine mutations. */
NR_API int nr_scheduler_on_observed_phase(void);
NR_API int nr_scheduler_request_stop(void);
#endif
