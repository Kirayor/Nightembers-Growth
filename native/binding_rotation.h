#ifndef NR_BINDING_ROTATION_H
#define NR_BINDING_ROTATION_H
#include "native_calls.h"
/* Internal same-current-graph rotation. No pipe accepts these permissions. */
void nr_provider_invalidate_effect_binding(uint64_t actor,uint64_t epoch);
int nr_route_owned_effect_missing(const nr_actor_binding*,uint32_t slot);
int nr_route_slot_empty(const nr_actor_binding*,uint32_t slot);
int nr_route_rotate_binding(const nr_actor_binding*,const nr_actor_binding*,int commit);
int nr_gate_rotate_binding(const nr_actor_binding*,const nr_actor_binding*,int commit);
int nr_live_host_rotate_binding(const nr_actor_binding*,int commit);
int nr_route_replace_binding(const nr_actor_binding*,const nr_actor_binding*,int commit);
int nr_live_host_replace_binding(const nr_actor_binding*,int commit);
int nr_marker_rotate_binding(const nr_actor_binding*,const nr_actor_binding*,int commit);
int nr_flask_rotate_binding(const nr_actor_binding*,const nr_actor_binding*,int commit);
int nr_transfer_rotate_binding(const nr_actor_binding*,const nr_actor_binding*,int commit);
int nr_hud_rotate_binding(const nr_actor_binding*,const nr_actor_binding*,int commit);
/* Only production's verified new expedition boundary may discard old events. */
int nr_live_host_new_run(const nr_actor_binding*);
int nr_marker_new_run(const nr_actor_binding*);
void nr_flask_new_run(void);
void nr_transfer_new_run(void);
void nr_hud_new_run(void);
int nr_combo_new_run(const nr_actor_binding*);
int nr_backlash_new_run(const nr_actor_binding*);
int nr_rune_proc_new_run(const nr_actor_binding*);
#endif
