#ifndef NR_PROVIDER_SOURCES_H
#define NR_PROVIDER_SOURCES_H
#include "runtime_gate.h"
typedef struct nr_weapon_quality {
    uint32_t definition,base_definition,reinforce_row,rarity,base_rarity,status;
} nr_weapon_quality;
typedef struct nr_provider_sources {
    uint32_t abi,profile_valid,phase_current,account_status;
    uint64_t process_started,uptime_ms,steam_id;
    uint64_t game_data,player_data,actor;
    uint32_t game_mode,play_phase,session_status,reserved;
    /* These are observed game fields, not a durable run ID or admission. */
} nr_provider_sources;
/* Fixed current-image readers. Never register/admit a scheduler, bind a host or
 * invent a saved-run identity. No command can supply the base or a pointer. */
void nr_provider_begin(void *module);
NR_API void nr_provider_phase(void);
int nr_provider_quality(uint32_t definition,nr_weapon_quality*);
typedef struct nr_weapon_metadata {
    uint32_t status,custom_status;int32_t custom_id;uint32_t base_definition;
    unsigned char weapon[0x244],custom[0x30];
} nr_weapon_metadata;
int nr_provider_weapon_metadata(uint32_t definition,int32_t custom_id,nr_weapon_metadata*);
int nr_provider_starter_parry_blessing(void);
int nr_provider_parry_weapon(uint32_t definition,int32_t override,int32_t *base_skill,uint16_t *weapon_type);
int nr_provider_effect_row(int32_t effect_id,uint64_t *address,unsigned char out[1024]);
int nr_provider_attachment_row(int32_t attachment_id,uint32_t size,unsigned char *out);
NR_API int nr_provider_sources_read(nr_provider_sources*);
uint64_t nr_provider_account_now(void);
typedef struct nr_actor_source {
    uint32_t abi,profile_valid,status,reason;
    uint64_t read_ms,epoch,game_data,actor,controller,container,handles;
    unsigned char controller_raw[56];
} nr_actor_source;
NR_API int nr_provider_actor_read(nr_actor_source*);
typedef struct nr_equipment_source {
    uint32_t abi,status,reason,hp_status;
    uint64_t read_ms,actor_epoch,actor;
    uint32_t handles[6],selected[2],selected_slots[2];
    unsigned char flags[6],padding[2];
    int32_t hp,max_hp;
} nr_equipment_source;
NR_API int nr_provider_equipment_read(nr_equipment_source*);
int nr_provider_equipment_at_event(nr_equipment_source*);
/* Read-only candidate. semantic_ready is compiled zero; no history event. */
typedef struct nr_grace_counter_packet {
    uint32_t abi,available,readable,reason,active;int32_t team_opened;
    uint32_t semantic_ready,reserved;
    uint64_t process_started,steam_id,actor_epoch,read_ms,provider_epoch,game_data_root,statistics_data,reserved2;
} nr_grace_counter_packet;
NR_API int nr_provider_grace_counter_read(nr_grace_counter_packet*);
#endif
