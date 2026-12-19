#ifndef NR_PICKUP_OBSERVATION_H
#define NR_PICKUP_OBSERVATION_H
#include "kill_marker.h"
/* Raw paired native pickup facts. Never a generated-item/rule receipt. */
typedef struct nr_pickup_observation {
    uint64_t sequence,scope_call_id,factory_call_id,entered_ms,returned_ms,steam_id,actor,actor_epoch;
    uint32_t uid,new_handle,flags,descriptor_kind,caller_rva,reason;
    nr_raw_invocation entry;nr_marker_item inventory_item;unsigned char payload[72];
} nr_pickup_observation;
typedef struct nr_pickup_observation_packet {
    uint32_t abi,enabled,lost,count,record_bytes,reserved;
    uint64_t process_started,source_epoch,read_ms,first_sequence,last_sequence;
    nr_pickup_observation records[4];
} nr_pickup_observation_packet;
void nr_pickup_observation_begin(void *module,int enabled);
void nr_pickup_observation_enter(const nr_lineage_record*);
void nr_pickup_observation_return(const nr_lineage_record*);
NR_API int nr_pickup_observations_read(uint64_t after,nr_pickup_observation_packet*);
typedef struct nr_pickup_ack {uint64_t process_started,source_epoch,expected_ack,consumed;} nr_pickup_ack;
NR_API int nr_pickup_observations_acknowledge(const nr_pickup_ack*);
#endif
