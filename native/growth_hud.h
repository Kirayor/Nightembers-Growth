#ifndef NR_GROWTH_HUD_H
#define NR_GROWTH_HUD_H
#include "native_calls.h"
#define NR_HUD_GROUPS 35
typedef struct nr_hud_group {int32_t base,icon;uint32_t maximum,reserved;unsigned char row[1024];} nr_hud_group;
typedef struct nr_hud_profile {uint32_t magic,abi,image_size,pe_timestamp,count,source,first_slot,reserved;nr_hud_group groups[35];} nr_hud_profile;
typedef struct nr_hud_request {
    uint32_t abi,reserved;uint64_t process_started,actor_key,actor_epoch,steam_id,revision,observed_ms;int32_t effects[36];
} nr_hud_request;
typedef struct nr_hud_group_status {uint32_t count;int32_t effect;uint32_t ordinary_absent,reason;} nr_hud_group_status;
typedef struct nr_hud_status {
    uint32_t abi,enabled,ready,reason;uint64_t process_started,actor_key,actor_epoch,steam_id,requested_revision,finished_revision,read_ms;
    nr_hud_group_status groups[35];
} nr_hud_status;
NR_API int nr_hud_begin(void*,const nr_hud_profile*);
NR_API int nr_hud_enqueue(const nr_hud_request*);
NR_API int nr_hud_read(nr_hud_status*);
int nr_hud_bind(const nr_actor_binding*,uint64_t process_started,uint64_t steam_id);
NR_API void nr_hud_phase(void);
int nr_reserve_hud_slots(uint64_t actor,uint64_t epoch);
#endif
