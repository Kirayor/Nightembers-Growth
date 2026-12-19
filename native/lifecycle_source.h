#ifndef NR_LIFECYCLE_SOURCE_H
#define NR_LIFECYCLE_SOURCE_H
#include "lineage_capture.h"
typedef struct nr_lifecycle_event {
    uint64_t sequence,call_id,entry_ms,observed_ms,steam_id,actor;
    uint32_t kind,source_kind,state,reason,mode_before,mode_after,phase_before,phase_after;
} nr_lifecycle_event;
typedef struct nr_lifecycle_packet {
    uint32_t abi,count,source_enabled,tracking;
    uint64_t epoch,process_started,read_ms,first_sequence,last_sequence,steam_id;
    uint32_t source_lost,current_readable,current_mode,current_phase;
    nr_lifecycle_event events[8];
} nr_lifecycle_packet;
void nr_lifecycle_begin(void *module,int enabled);
void nr_lifecycle_stop(void);
void nr_lifecycle_enter(uint64_t call_id,uint32_t kind);
void nr_lifecycle_observe(const nr_lineage_record*);
NR_API int nr_lifecycle_read(uint64_t after,nr_lifecycle_packet*);
uint64_t nr_lifecycle_boundary_generation(void);
#endif
