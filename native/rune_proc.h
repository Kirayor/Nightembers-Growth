#ifndef NR_RUNE_PROC_H
#define NR_RUNE_PROC_H
#include "kill_marker.h"
#define NR_RUNE_PROC_CAPACITY 64
#define NR_RUNE_PROC_SLOT 96
typedef struct nr_rune_proc_profile {uint32_t magic,abi,image_size,pe_timestamp,source,reserved,listener,marker;unsigned char rows[2][1024];} nr_rune_proc_profile;
typedef struct nr_rune_proc_event {nr_marker_event context;uint32_t balance_status;int32_t balance;uint64_t listener_node,marker_node,marker_row;} nr_rune_proc_event;
typedef struct nr_rune_proc_packet {
    uint32_t abi,enabled,ready,lost,count,listener,marker,reserved;
    uint64_t process_started,actor_key,actor_epoch,read_ms,first_sequence,last_sequence,acknowledged;
    uint32_t balance_status;int32_t balance;nr_rune_proc_event records[4];
} nr_rune_proc_packet;
typedef struct nr_rune_proc_action {uint32_t abi;int32_t before,after,delta;uint64_t process_started,actor_epoch,sequence,call_id;} nr_rune_proc_action;
NR_API int nr_rune_proc_begin(void*,const nr_rune_proc_profile*);
int nr_rune_proc_phase(const nr_actor_binding*,uint64_t,uint64_t);
void nr_rune_proc_set_ready(int);
int nr_rune_proc_rotate_binding(const nr_actor_binding*,const nr_actor_binding*,int);
void nr_rune_proc_observe(const nr_lineage_record*,const nr_effect_point*);
NR_API int nr_rune_proc_read(uint64_t,nr_rune_proc_packet*);
NR_API int nr_rune_proc_acknowledge(const nr_marker_ack*);
int nr_rune_proc_apply(const nr_actor_binding*,const nr_operation*);
int nr_rune_proc_receipt(const nr_actor_binding*,const nr_operation*,char*,size_t,uint32_t*);
int nr_reserve_rune_proc_slot(uint64_t,uint64_t);
int nr_route_remove_loaded_effect(const nr_actor_binding*,int32_t,int32_t,uint64_t);
#endif
