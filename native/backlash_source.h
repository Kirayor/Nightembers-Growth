#ifndef NR_BACKLASH_SOURCE_H
#define NR_BACKLASH_SOURCE_H
#include "effect_probe.h"
#include "native_calls.h"
typedef struct nr_backlash_profile {uint32_t magic,abi,image_size,pe_timestamp,source,reserved,listener_base,marker_base;unsigned char rows[10][1024];} nr_backlash_profile;
typedef struct nr_backlash_group {uint64_t generation,expires_ms;uint32_t state,reason;float remaining;uint32_t marker_id;} nr_backlash_group;
typedef struct nr_backlash_status {
    uint32_t abi,enabled,ready,reason,eligible_mask,known_mask,active_mask,reserved;
    uint64_t process_started,source_epoch,actor_key,actor_epoch,steam_id,read_ms,revision,last_call_id;
    nr_backlash_group groups[3];
} nr_backlash_status;
NR_API int nr_backlash_begin(void*,const nr_backlash_profile*);
NR_API int nr_backlash_read(nr_backlash_status*);
int nr_backlash_phase(const nr_actor_binding*,uint64_t,uint64_t);
void nr_backlash_set_ready(int);
int nr_backlash_rotate_binding(const nr_actor_binding*,const nr_actor_binding*,int);
void nr_backlash_observe(const nr_lineage_record*,const nr_effect_point*);
int nr_reserve_backlash_slots(uint64_t,uint64_t);
int nr_route_remove_loaded_effect(const nr_actor_binding*,int32_t,int32_t,uint64_t);
#endif
