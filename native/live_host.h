#ifndef NR_LIVE_HOST_H
#define NR_LIVE_HOST_H
#include "native_calls.h"
typedef struct nr_effect_payload { uint32_t abi;int32_t template_id,source;uint32_t count;nr_scalar_field fields[NR_FIELD_LIMIT]; } nr_effect_payload;
/* Admission is independent of result support. supports must reject every
 * field whose actual engine consumption/refresh cannot be verified. Missing
 * providers refuse before any native write. A NULL plan in refresh/verify
 * means removal, including replacement of an old template/source. No RPC
 * registers these callbacks. */
typedef int (*nr_effect_support_fn)(const nr_actor_binding*,const nr_effect_payload*);
typedef int (*nr_effect_refresh_fn)(const nr_actor_binding*,uint32_t slot,const nr_effect_payload*);
typedef int (*nr_effect_verify_fn)(const nr_actor_binding*,uint32_t slot,const nr_effect_payload*);
NR_API int nr_live_host_effect_provider(nr_effect_support_fn,nr_effect_refresh_fn,nr_effect_verify_fn,uint32_t proofs);
/* Explicit opt-in to the real clamp-only HP refresher for C-supplied HP
 * template IDs. No bootstrap/RPC registration and no automatic source choice. */
NR_API int nr_live_host_hp_provider(const int32_t *template_ids,uint32_t count,uint32_t proofs);
/* First production lane: C's physical-output and HP-cost templates only.
 * Uses real node getters and the complete clamp-only HP refresh routine. */
NR_API int nr_live_host_scalar_provider(const int32_t physical_templates[3],const int32_t hp_cost_templates[3],uint32_t proofs);
int nr_live_host_general_provider(nr_effect_support_fn,nr_effect_refresh_fn,nr_effect_verify_fn,uint32_t proofs);
/* Wire payload contains a journal-assigned domain handle, never game pointers. */
typedef struct nr_attachment_payload {
    uint32_t abi,reserved;uint64_t item_key;uint32_t handle,definition;int32_t before[3],after[3];
} nr_attachment_payload;
typedef struct nr_item_binding {
    /* NULL proxy requests a temporary made by the pinned engine constructor;
     * no temporary pointer is retained in this binding. */
    uint64_t key,revision;void *proxy,*item;uint32_t handle,definition;
} nr_item_binding;
/* Native provider proves ownership/lineage and performs verified actor refresh.
 * A cache rebuild by itself cannot satisfy verify. No RPC exposes these APIs. */
typedef int (*nr_attachment_refresh_fn)(const nr_actor_binding*,const nr_item_binding*,const int32_t after[3]);
typedef int (*nr_attachment_verify_fn)(const nr_actor_binding*,const nr_item_binding*,const int32_t after[3]);
NR_API int nr_live_host_attachment_provider(nr_attachment_refresh_fn,nr_attachment_verify_fn,uint32_t proofs);
/* Concrete listener-free identity provider. New and replaced namespace IDs
 * come from C; foreign slots are preserved, never overwritten. */
NR_API int nr_live_host_identity_attachments(const int32_t *ids,uint32_t count,
    const int32_t *legacy_ids,uint32_t legacy_count,uint32_t proofs);
NR_API int nr_live_host_bind_item(uint64_t owner,uint64_t epoch,const nr_item_binding*,uint32_t proofs);
NR_API int nr_live_host_forget_item(uint64_t owner,uint64_t epoch,uint64_t item_key);
/* Current owned native nodes/row values for a verified provider's snapshot.
 * Failure/full means unavailable; partial output must never be published. */
NR_API int nr_live_host_effects_json(uint64_t owner,uint64_t epoch,char *out,uint32_t capacity,uint32_t *size);
/* Host binding is performed from the actual admitted game phase with stable
 * actor/domain epochs, never by a pipe command or a raw snapshot heuristic. */
NR_API int nr_live_host_bind(const nr_actor_binding *actors,uint32_t count,uint32_t proofs);
NR_API int nr_live_host_rebind(uint32_t index,const nr_actor_binding *replacement,int old_actor_destroyed_verified,uint32_t proofs);
#endif
