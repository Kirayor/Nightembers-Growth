#ifndef NR_EFFECT_PROBE_H
#define NR_EFFECT_PROBE_H
#include "lineage_capture.h"
typedef struct nr_effect_point {
    uint32_t status,local_actor,hp_status,reserved;
    uint64_t actor,container,node,row,loaded_row,lookup_out;
    int32_t effect_id,source,hp,max_hp;
    uint32_t node_flags,node_hp_bits,node_physical_bits,loaded_hp_bits,loaded_physical_bits,lookup_id,lookup_format,matches;
} nr_effect_point;
typedef struct nr_effect_trace {
    uint64_t sequence,call_id,parent_id,entered_ms,returned_ms,caller,return_value;
    uint32_t kind,thread,state,observed_phase,return_f32_bits,reserved;
    nr_effect_point before,after;
} nr_effect_trace;
typedef struct nr_effect_packet {
    uint32_t abi,record_size,count,active;
    uint64_t epoch,process_started,read_ms,first_sequence,last_sequence;
    uint32_t lost,reserved;
    nr_effect_trace records[8];
} nr_effect_packet;
#define NR_EFFECT_HISTORY 65536
#define NR_EFFECT_BULK_PAGE 256
typedef struct nr_effect_header {
    uint32_t abi,record_size,count,active;
    uint64_t epoch,process_started,read_ms,first_sequence,last_sequence;
    uint32_t lost,reserved;
} nr_effect_header;
typedef struct nr_effect_bulk_packet {nr_effect_header header;nr_effect_trace records[NR_EFFECT_BULK_PAGE];} nr_effect_bulk_packet;
void nr_effect_probe_begin(void *module,int active);
void nr_effect_probe_end(void);
void nr_effect_probe_snapshot(nr_lineage_record*,int after);
void nr_effect_probe_observe(const nr_lineage_record*);
NR_API int nr_effect_probe_read(uint64_t after,nr_effect_packet*);
NR_API int nr_effect_probe_read_bulk(uint64_t after,nr_effect_bulk_packet*);
#endif
