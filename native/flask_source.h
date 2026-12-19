#ifndef NR_FLASK_SOURCE_H
#define NR_FLASK_SOURCE_H
#include "kill_marker.h"
#define NR_FLASK_CAPACITY 64
typedef struct nr_ailment_value {uint32_t status;int32_t threshold,remaining;uint32_t active,immune,triggers;} nr_ailment_value;
typedef struct nr_ailment_snapshot {uint64_t uptime_ms,module;uint32_t fp_status;int32_t fp;nr_ailment_value values[7];} nr_ailment_snapshot;
typedef struct nr_flask_event {nr_marker_event context;nr_ailment_snapshot observation;} nr_flask_event;
typedef struct nr_flask_packet {
    uint32_t abi,enabled,ready,lost,count,reserved[3];
    uint64_t process_started,actor_key,actor_epoch,read_ms,first_sequence,last_sequence,acknowledged;
    nr_ailment_snapshot current;nr_flask_event records[4];
} nr_flask_packet;
/* field 0..6 is an ailment, 7 is FP. amount_bits is f32 buildup or integer
 * FP target. The witness is native-owned and cannot be synthesized by IPC. */
typedef struct nr_flask_action {
    uint32_t abi,field;int32_t threshold,remaining;uint32_t amount_bits,active,immune,reserved;
    uint64_t process_started,actor_epoch,sequence,call_id;
} nr_flask_action;
NR_API int nr_flask_begin(void *module);
int nr_flask_phase(const nr_actor_binding*,uint64_t process_started,uint64_t steam_id);
void nr_flask_set_ready(int ready);
void nr_flask_observe(const nr_lineage_record*);
NR_API int nr_flask_read(uint64_t after,nr_flask_packet*);
NR_API int nr_flask_acknowledge(const nr_marker_ack*);
int nr_flask_apply(const nr_actor_binding*,const nr_operation*);
int nr_flask_action_receipt(const nr_actor_binding*,const nr_operation*,char *out,size_t capacity,uint32_t *size);
#endif
