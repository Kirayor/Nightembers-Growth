#ifndef NIGHTEMBERS_RUNTIME_GATE_H
#define NIGHTEMBERS_RUNTIME_GATE_H
#include <stdint.h>
#ifdef NR_BUILD
#define NR_API __declspec(dllexport)
#else
#define NR_API __declspec(dllimport)
#endif
#ifdef __cplusplus
extern "C" {
#endif
#define NR_ABI 1
#define NR_BLOB 2048
#define NR_MAX_ACTORS 3
#define NR_SLOTS_PER_ACTOR 96
/* Private effect bookkeeping has one additional internal slot. The public
 * item/status capacity and generic projection allocation remain96. */
#define NR_ISOLATED_SLOTS_PER_ACTOR 97
#define NR_QUEUE 256
enum nr_status { NR_PENDING=0, NR_APPLIED=1, NR_ALREADY_APPLIED=2, NR_UNSUPPORTED=3,
                 NR_STALE=4, NR_FAILED=5, NR_UNCERTAIN=6, NR_FULL=7 };
enum nr_kind { NR_EFFECT_UPSERT=1, NR_EFFECT_REMOVE=2, NR_RESOURCE_DELTA=3,
               NR_AILMENT_ADD=4, NR_ATTACHMENT_REPLACE=5, NR_DISPLAY_UPDATE=6 };
enum nr_proof { NR_ABI_VERIFIED=1, NR_THREAD_VERIFIED=2, NR_ACTOR_VERIFIED=4,
                NR_READBACK_VERIFIED=8, NR_LEGACY_SUPPRESSED=16, NR_ACTOR_ISOLATED=32 };
#define NR_REQUIRED_PROOFS 63
/* Keys are bridge domain handles, NEVER game pointers or definition IDs.
 * Payload is the validated contract JSON; the host resolves native arguments.
 * The gate does not invent a function signature for the static RVA candidates. */
typedef struct nr_operation {
    uint32_t abi, kind;
    uint64_t ticket, actor_key, actor_epoch, item_revision;
    uint64_t deadline_ms;
    uint64_t source_revision;
    char source_key[128];
    uint32_t payload_size;
    unsigned char payload[NR_BLOB];
} nr_operation;
typedef struct nr_snapshot {
    uint64_t actor_key, actor_epoch, item_revision;
    uint32_t size;
    unsigned char data[NR_BLOB];
} nr_snapshot;
typedef struct nr_receipt {
    uint64_t ticket;
    uint32_t status, native_slot;
    nr_snapshot observed;
} nr_receipt;
/* Host retains callbacks + objects for the full registration lifetime. observe
 * and apply run ONLY from the verified phase callback; verify compares actual
 * postflight state, rather than treating a function return as application. */
typedef struct nr_host {
    uint32_t abi, proof_flags, game_thread_id;
    void *context;
    int (*observe)(void*, const nr_operation*, nr_snapshot*);
    int (*apply)(void*, const nr_operation*, uint32_t, const nr_snapshot*);
    int (*verify)(void*, const nr_operation*, const nr_snapshot*, const nr_snapshot*);
    int (*remove_owned)(void*, uint64_t actor_key, uint64_t epoch, const char *source, uint32_t slot);
} nr_host;
NR_API int nr_bind(const nr_host*);
NR_API int nr_submit(const nr_operation*);
NR_API int nr_source_fence(uint64_t actor,uint64_t epoch,const char *source,uint64_t revision);
NR_API int nr_cancel_ticket(uint64_t ticket);
NR_API int nr_poll(uint64_t ticket, nr_receipt*);
int nr_applied_operation(uint64_t ticket,nr_operation*,nr_receipt*);
NR_API int nr_on_phase(uint64_t now_ms);
NR_API int nr_invalidate_actor_on_phase(uint64_t actor_key,uint64_t actor_epoch,int destroyed_verified);
/* Shutdown must be called by the registered phase before unloading. Failure
 * keeps the module bound; unloading a live callback is forbidden. */
NR_API int nr_shutdown_on_phase(void);
NR_API uint32_t nr_capabilities(void);
/* Read-only admission check for in-process evidence/cleanup providers. */
NR_API int nr_admitted_thread(void);
/* Production capacity stop completes queued requests without invoking a host. */
void nr_capacity_refuse_pending(void);
int nr_reserve_marker_slot(uint64_t actor,uint64_t epoch);
#ifdef __cplusplus
}
#endif
#endif
