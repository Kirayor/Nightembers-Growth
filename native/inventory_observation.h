#ifndef NR_INVENTORY_OBSERVATION_H
#define NR_INVENTORY_OBSERVATION_H
#include "kill_marker.h"
#define NR_INVENTORY_OBSERVATION_LIMIT 256
typedef struct nr_inventory_observed_item {
    nr_marker_item identity;
    uint64_t address;
    unsigned char native_item[0x108],inventory_entry[20];
    uint32_t reserved;
} nr_inventory_observed_item;
typedef struct nr_inventory_observation_request {uint64_t generation;uint32_t after,reserved;} nr_inventory_observation_request;
typedef struct nr_inventory_observation_packet {
    uint32_t abi,valid,reason,count,next_index,done,total,reserved;
    uint64_t process_started,creation_epoch,generation,read_ms,steam_id,actor,actor_epoch,item_manager,local_inventory;
    nr_inventory_observed_item items[8];
} nr_inventory_observation_packet;
NR_API int nr_inventory_observation_read(const nr_inventory_observation_request*,nr_inventory_observation_packet*);
int nr_inventory_recent_item(uint64_t actor,uint64_t actor_epoch,uint64_t steam,uint32_t handle,nr_marker_item *out,uint64_t *source_epoch);
#endif
