#ifndef NR_PRODUCTION_HOST_H
#define NR_PRODUCTION_HOST_H
#include "runtime_gate.h"
#define NR_PRODUCTION_MAGIC 0x4e525052
/* Versioned local candidate policy, never accepted through the pipe. All IDs
 * are supplied by C's reviewed sandbox resources, not by a rule decision.
 * A legacy span of length 122 encodes exactly base+0..99,+120,+121;
 * other spans are inclusive. Unallocated family gaps are never owned. */
typedef struct nr_production_profile {
    uint32_t magic,abi,image_size,pe_timestamp;
    uint32_t row_capacity,identity_count,legacy_count,range_count;
    int32_t physical[3],hp[3],identity_ids[1024],legacy_ids[1024],legacy_ranges[512][2];
} nr_production_profile;
/* Finite journal agreement only. No pointers, code offsets or proof flags. */
typedef struct nr_production_claim {uint64_t process_started,actor_epoch,actor_key,steam_id;} nr_production_claim;
typedef struct nr_production_item {
    uint64_t key,revision,checked_ms,native_version;
    uint32_t handle,definition,identity_cache;int32_t attachments[3];
} nr_production_item;
enum nr_production_reason {NR_PROD_DISABLED,NR_PROD_WAIT_PHASE,NR_PROD_WAIT_ORIGIN,NR_PROD_WAIT_ACCOUNT,
    NR_PROD_WAIT_ACTOR,NR_PROD_WAIT_JOURNAL,NR_PROD_WAIT_LEGACY,NR_PROD_WAIT_TEMPLATES,NR_PROD_WAIT_PROVIDERS,
    NR_PROD_WAIT_ITEMS,NR_PROD_READY,NR_PROD_SCOPE_CHANGED,NR_PROD_ROW_CAPACITY,NR_PROD_FAILED};
typedef struct nr_production_status {
    uint32_t abi,enabled,ready,reason;
    uint64_t process_started,actor_key,actor_epoch,read_ms,steam_id;
    uint32_t proof_flags,legacy_removed,rows_used,row_capacity,item_count;int32_t native_source;uint32_t reserved[2];
    nr_production_item items[NR_SLOTS_PER_ACTOR];
    uint32_t effects_size,effects_status;char effects[32768];
} nr_production_status;
NR_API int nr_production_begin(void *module,const nr_production_profile*);
NR_API void nr_production_phase(void);
NR_API int nr_production_journal(const nr_production_claim*);
NR_API int nr_production_read(nr_production_status*);
int nr_production_scope_ready(const nr_production_claim*);
#endif
