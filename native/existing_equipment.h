#ifndef NR_EXISTING_EQUIPMENT_H
#define NR_EXISTING_EQUIPMENT_H
#include "kill_marker.h"
/* Present ownership evidence only. No allocation/receipt/UUID is synthesized. */
typedef struct nr_existing_equipment_item {
    nr_marker_item item;
    nr_weapon_quality quality;
    nr_weapon_metadata metadata;
} nr_existing_equipment_item;
typedef struct nr_existing_equipment {
    uint32_t abi,valid,reason,reserved;
    uint64_t process_started,steam_id,read_ms,creation_epoch;
    nr_equipment_source equipment;
    nr_existing_equipment_item items[6];
} nr_existing_equipment;
void nr_existing_equipment_phase(void);
NR_API int nr_existing_equipment_read(nr_existing_equipment*);
#endif
