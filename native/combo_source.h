#ifndef NR_COMBO_SOURCE_H
#define NR_COMBO_SOURCE_H
#include "kill_marker.h"
typedef struct nr_combo_profile {
    uint32_t magic,abi,image_size,pe_timestamp,source,reserved,listener_base,marker_base;
    unsigned char rows[6][1024];
} nr_combo_profile;
typedef struct nr_combo_status {
    uint32_t abi,enabled,ready,reason,stage,eligible,listener_mask,marker_mask;
    uint64_t process_started,source_epoch,actor_key,actor_epoch,steam_id,read_ms,revision,counter_value;
    float marker_remaining[3];uint32_t reserved;
} nr_combo_status;
NR_API int nr_combo_begin(void*,const nr_combo_profile*);
NR_API int nr_combo_read(nr_combo_status*);
int nr_combo_phase(const nr_actor_binding*,uint64_t,uint64_t);
void nr_combo_set_ready(int);
int nr_combo_rotate_binding(const nr_actor_binding*,const nr_actor_binding*,int);
int nr_reserve_combo_slots(uint64_t,uint64_t);
int nr_route_remove_loaded_effect(const nr_actor_binding*,int32_t,int32_t,uint64_t);
#endif
