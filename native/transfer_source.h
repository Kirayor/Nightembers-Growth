#ifndef NR_TRANSFER_SOURCE_H
#define NR_TRANSFER_SOURCE_H
#include "kill_marker.h"
#define NR_TRANSFER_CAPACITY 256
void nr_transfer_placement_stat(int result);
typedef struct nr_transfer_event {
    uint64_t sequence,call_id,scope_id,occurred_ms,actor_key,actor_epoch,steam_id,creation_epoch;
    uint32_t kind,uid,old_handle,new_handle;
    nr_marker_item old_item,new_item;
    unsigned char payload[0x48];
} nr_transfer_event;
typedef struct nr_transfer_packet {
    uint32_t abi,enabled,ready,lost,count,reserved;
    uint64_t process_started,source_epoch,actor_key,actor_epoch,steam_id,read_ms,first_sequence,last_sequence,acknowledged;
    nr_transfer_event records[4];
} nr_transfer_packet;
typedef struct nr_transfer_ack {uint64_t process_started,source_epoch,actor_epoch,expected_ack,consumed;} nr_transfer_ack;
void nr_transfer_begin(void *module,int enabled);
void nr_transfer_set_ready(int ready);
void nr_transfer_enter(const nr_lineage_record*);
void nr_transfer_return(const nr_lineage_record*);
void nr_transfer_abandon(void);
int nr_transfer_pending_handle(uint32_t handle);
int nr_transfer_holds_creation(uint64_t creation_id);
int nr_transfer_bind(const nr_actor_binding*,uint64_t process_started,uint64_t steam_id);
NR_API void nr_transfer_phase(void);
NR_API int nr_transfer_read(uint64_t after,nr_transfer_packet*);
NR_API int nr_transfer_acknowledge(const nr_transfer_ack*);
/* Internal UID-proven admission, never an IPC permission flag. */
int nr_creation_transfer_admit(const nr_marker_item *old_item,uint32_t new_handle,uint64_t occurred_ms,nr_marker_item *new_item,uint64_t *creation_epoch);
int nr_creation_transfer_absent(const nr_marker_item *old_item);
#endif
