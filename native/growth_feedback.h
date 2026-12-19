#ifndef NR_GROWTH_FEEDBACK_H
#define NR_GROWTH_FEEDBACK_H
#include "native_calls.h"
#define NR_FEEDBACK_MAGIC 0x4e524746
typedef struct nr_feedback_profile {
    uint32_t magic,abi,image_size,pe_timestamp;
    int32_t pulse,source,physical[3];uint32_t reserved[3];
    unsigned char row[1024];
} nr_feedback_profile;
typedef struct nr_feedback_request {
    uint32_t abi,reserved;
    uint64_t process_started,actor_key,actor_epoch,steam_id,sequence,call_id,ticket,source_revision;
} nr_feedback_request;
/* NR_APPLIED means one phase invocation returned, not that graphics rendered. */
typedef struct nr_feedback_receipt {
    uint32_t abi,status,reason,reserved;uint64_t call_id,ticket,queued_ms,finished_ms;
} nr_feedback_receipt;
NR_API int nr_feedback_begin(void*,const nr_feedback_profile*);
NR_API int nr_feedback_request_once(const nr_feedback_request*,nr_feedback_receipt*);
NR_API int nr_feedback_read(uint64_t call_id,nr_feedback_receipt*);
void nr_feedback_before(const nr_operation*,const nr_actor_binding*,int previous_slot,int32_t template_id,const nr_scalar_field*,uint32_t count);
void nr_feedback_verified(const nr_operation*,const nr_actor_binding*,uint32_t slot);
NR_API void nr_feedback_phase(void);
#endif
