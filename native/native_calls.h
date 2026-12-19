#ifndef NR_NATIVE_CALLS_H
#define NR_NATIVE_CALLS_H
#include "runtime_gate.h"
#define NR_PARAM_SIZE 1024
#define NR_ROUTE_ENTRIES 4
#define NR_FIELD_LIMIT 48
enum nr_route_entry { NR_ACTOR_APPLY, NR_REMOVE_NODE, NR_ITEM_UPDATE, NR_ITEM_REBUILD };
/* Generated static profile supplies bytes, NOT permission to invoke them. */
typedef struct nr_route_profile {
    uint32_t abi, image_size, pe_timestamp, controller_vtable_rva;
    uint32_t rva[NR_ROUTE_ENTRIES];
    unsigned char prefix[NR_ROUTE_ENTRIES][16];
} nr_route_profile;
typedef struct nr_actor_binding {
    uint64_t key, epoch;
    void *actor, *controller, *container;
    uint32_t game_thread_id;
} nr_actor_binding;
enum nr_field_format { NR_F32=1,NR_S32=2,NR_U32=3,NR_S16=4,NR_U16=5,NR_S8=6,NR_U8=7 };
typedef struct nr_scalar_field { uint32_t offset,bits,format; } nr_scalar_field;
NR_API int nr_route_prepare(void *module_base, const nr_route_profile *profile);
/* Optional bounded immutable rows, selected before any actor admission.
 * Published rows are never rewritten/reused during the module lifetime. */
NR_API int nr_route_immutable_rows(uint32_t capacity);
NR_API int nr_route_row_usage(uint32_t *used,uint32_t *capacity);
/* Narrow sandbox admission evidence, callable only from the observed engine
 * callback. Source 16 is an engine argument, never an ownership namespace. */
NR_API int nr_route_sandbox_source(const nr_actor_binding*,int32_t *source);
NR_API int nr_route_sandbox_legacy(const nr_actor_binding*,const int32_t (*ranges)[2],uint32_t count,uint32_t *removed);
NR_API int nr_route_template_absent(const nr_actor_binding*,int32_t id);
/* Capture-only preparation never enables calls. The host must subsequently
 * admit the verified callback/object ABI and exclusion for this epoch. */
NR_API int nr_route_admit(const nr_actor_binding *actor, uint32_t proof_flags);
/* Applies a resolved C-owned template then swaps ONLY this actor's effect node
 * to a retained private row. No shared PARAM repository row is ever changed.
 * All supplied field offsets must come from C's checked SpEffect schema.
 * Updates publish an inactive row with one atomic pointer swap; the previous
 * row is unchanged until a subsequent admitted exclusive phase reuses it. */
NR_API int nr_isolated_upsert(const nr_actor_binding*, uint32_t logical_slot, int32_t template_id,
                             int32_t native_source, const nr_scalar_field*, uint32_t field_count);
NR_API int nr_isolated_remove(const nr_actor_binding*, uint32_t logical_slot);
NR_API int nr_isolated_verify(const nr_actor_binding*, uint32_t logical_slot);
NR_API int nr_isolated_snapshot(const nr_actor_binding*, uint32_t logical_slot, unsigned char out[NR_PARAM_SIZE]);
int nr_isolated_node_identity(const nr_actor_binding*,uint32_t slot,uint64_t *node,uint64_t *row);
typedef struct nr_effect_consumption {
    uint32_t abi,hp_node_bits,physical_node_bits,hp_aggregate_bits;
    int32_t hp,max_hp;
    uint32_t hp_status,reserved;
} nr_effect_consumption;
/* Typed engine getters, only on the independently admitted actor phase. This
 * does not refresh max HP or prove damage against a target. No pointer RPC. */
NR_API int nr_effect_consumers_ready(const nr_actor_binding*);
NR_API int nr_isolated_consumption(const nr_actor_binding*,uint32_t slot,nr_effect_consumption*);
NR_API int nr_isolated_attack_consumption(const nr_actor_binding*,uint32_t slot,uint32_t bits[5]);
typedef struct nr_hp_refresh_result {
    uint32_t abi,aggregate_bits;
    int32_t base_hp,hp,max_hp,expected_max_hp,hp_before,max_hp_before;
} nr_hp_refresh_result;
/* Full callable 428BF0 entry, DL=0: clamp current HP, never add HP. FP/stamina
 * must already match their engine calculations before this can write. */
NR_API int nr_hp_refresh_preflight(const nr_actor_binding*,nr_hp_refresh_result*);
NR_API int nr_hp_refresh_clamped(const nr_actor_binding*,nr_hp_refresh_result*);
typedef struct nr_resource_refresh_result {
    uint32_t abi,reserved;int32_t current[3],maximum[3],base_value[3],expected[3];
    int32_t secondary[2],expected_secondary[2],before_current[3],before_maximum[3];uint32_t aggregate_bits[3];
} nr_resource_refresh_result;
/* The same pinned complete 428BF0/DL=0 body computes HP/FP/stamina maxima.
 * Unlike the HP-only lane, these guards permit intended FP/stamina changes
 * but still prove clamp-only current values and both secondary cache values. */
NR_API int nr_resources_preflight(const nr_actor_binding*,nr_resource_refresh_result*);
NR_API int nr_resources_refresh_clamped(const nr_actor_binding*,nr_resource_refresh_result*);
NR_API int nr_hp_template_ready(const nr_actor_binding*,int32_t template_id);
/* Source of this weapon SLOT path only. Never a default for actor-owned
 * outputs, proof of a selected item, or an allocation of a new source enum. */
NR_API int nr_effect_weapon_slot_source(const nr_actor_binding*,uint32_t slot,int32_t *source);
NR_API int nr_route_actor_valid(const nr_actor_binding*);
int nr_route_pulse(const nr_actor_binding*,int32_t id,int32_t source);
/* Exact proxy and item identity supplied by native capture; never reconstructed
 * from a pointer guess. Returns cache verification only; actor refresh requires
 * the enclosing host's separate postflight before any applied game ack. */
NR_API int nr_attachment_candidate(const nr_actor_binding*, void *item_proxy, void *item,
                                  uint32_t expected_handle, uint32_t expected_definition,
                                  const int32_t expected_attach[3], const int32_t replacement[3]);
NR_API int nr_attachment_snapshot(const nr_actor_binding*,void *item_proxy,void *item,
                                 uint32_t expected_handle,uint32_t expected_definition,int32_t out_attach[3]);
/* A temporary is constructed/destroyed by the pinned engine routines. Its
 * address never escapes this call. These still require the admitted actor;
 * constructing a proxy does not prove actor refresh or effect application. */
NR_API int nr_attachment_snapshot_owned(const nr_actor_binding*,void *item,uint32_t expected_handle,
                                       uint32_t expected_definition,int32_t out_attach[3]);
NR_API int nr_attachment_candidate_owned(const nr_actor_binding*,void *item,uint32_t expected_handle,
                                        uint32_t expected_definition,const int32_t before[3],const int32_t after[3]);
typedef struct nr_item_object_status {uint32_t abi,active;uint64_t constructed,destroyed,failed;} nr_item_object_status;
/* Identity-only attachments have no actor listener list. This verifies the
 * actual rebuilt item cache, not a character refresh or damage result. */
NR_API int nr_attachment_identity_cache(const nr_actor_binding*,void *item,uint32_t handle,
    uint32_t definition,const int32_t expected[3]);
typedef struct nr_attachment_cache_result {
    uint32_t abi,passive_count,hit_count,reserved;int32_t passive[18],hit[18];unsigned char flags[18];
} nr_attachment_cache_result;
/* Recompute only an isolated copy through the pinned real engine cache body;
 * compare the real item's complete passive/hit lists and native condition bits.
 * This proves item cache routing, not that a combat condition has occurred. */
NR_API int nr_attachment_native_cache(const nr_actor_binding*,void *item,uint32_t handle,
    uint32_t definition,const int32_t expected[3],nr_attachment_cache_result*);
typedef struct nr_attachment_slot_refresh {
    uint32_t mask,handles[6];unsigned char flags[6];
} nr_attachment_slot_refresh;
NR_API int nr_attachment_slots_suspend(const nr_actor_binding*,void *item,uint32_t handle,nr_attachment_slot_refresh*);
NR_API int nr_attachment_slots_resume(const nr_actor_binding*,const nr_attachment_slot_refresh*);
NR_API int nr_item_object_read(nr_item_object_status*);
NR_API int nr_route_forget(const nr_actor_binding*, int actor_destroyed_verified);
int nr_route_remove_loaded_effect(const nr_actor_binding*,int32_t,int32_t,uint64_t);
#endif
