#ifndef NR_KILL_MARKER_H
#define NR_KILL_MARKER_H
#include "native_calls.h"
#include "creation_receipts.h"
#include "effect_probe.h"
#define NR_MARKER_MAGIC 0x4e524b4d
#define NR_MARKER_SLOT 95
#define NR_MARKER_CAPACITY 64
/* C supplies two actual serialized rows. No rule values or semantic proof can
 * be submitted by IPC. Bootstrap ABI5 opts into this separate candidate. */
typedef struct nr_marker_profile {
    uint32_t magic,abi,image_size,pe_timestamp;
    int32_t listener,pulse,source,reserved;
    unsigned char listener_row[1024],pulse_row[1024];
} nr_marker_profile;
typedef struct nr_marker_item {
    uint64_t creation_id,native_version,domain_key,domain_revision;
    uint32_t handle,definition;int32_t custom_id,attachments[3];
    char domain_uuid[40];
} nr_marker_item;
typedef struct nr_marker_event {
    uint64_t sequence,call_id,parent_id,entered_ms,returned_ms;
    uint64_t actor_key,actor_epoch,steam_id,creation_epoch;
    uint32_t thread,kind,state,equipment_valid;
    nr_equipment_source equipment;
    nr_marker_item items[6];
} nr_marker_event;
typedef struct nr_marker_packet {
    uint32_t abi,enabled,listener_ready,semantic_ready,lost,count;
    int32_t listener,pulse;
    uint64_t process_started,actor_key,actor_epoch,read_ms,first_sequence,last_sequence,acknowledged;
    uint32_t current_valid,reserved;
    nr_equipment_source current_equipment;
    nr_marker_item current_items[6];
    nr_marker_event records[4];
} nr_marker_packet;
typedef struct nr_marker_ack {uint64_t process_started,actor_epoch,expected_ack,consumed;} nr_marker_ack;
typedef struct nr_growth_event {
    nr_marker_event context;
    uint64_t listener_node,listener_row;
    uint32_t route,successor_caller,growth_caller,origin_caller;
} nr_growth_event;
typedef struct nr_growth_packet {
    uint32_t abi,enabled,ready,lost,count;int32_t listener,pulse;uint32_t reserved;
    uint64_t process_started,producer_key,actor_key,actor_epoch,read_ms,first_sequence,last_sequence,acknowledged;
    nr_growth_event records[4];
} nr_growth_packet;
typedef struct nr_growth_ack {uint64_t process_started,producer_key,actor_epoch,expected_ack,consumed;} nr_growth_ack;
NR_API int nr_growth_begin(void *module);
NR_API int nr_growth_read(uint64_t,nr_growth_packet*);
NR_API int nr_growth_acknowledge(const nr_growth_ack*);
NR_API int nr_marker_begin(void *module,const nr_marker_profile*);
int nr_marker_phase(const nr_actor_binding*,uint64_t process_started,uint64_t steam_id);
/* Internal hook return consumer. Only the configured actual apply invocation
 * is eligible; getters, lookups, node scans and rune deltas cannot emit it. */
void nr_marker_set_ready(int ready);
void nr_marker_items_pending(const nr_actor_binding *current);
void nr_marker_observe(const nr_lineage_record*,const nr_effect_point*);
int nr_creation_marker_items(uint64_t actor,const uint32_t handles[6],nr_marker_item out[6],uint64_t *creation_epoch);
NR_API int nr_marker_read(uint64_t after,nr_marker_packet*);
NR_API int nr_marker_acknowledge(const nr_marker_ack*);
int nr_marker_witness(uint64_t process,uint64_t epoch,uint64_t sequence,uint64_t call,nr_marker_event*);
#endif
