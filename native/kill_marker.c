#define NR_BUILD
#include "kill_marker.h"
#include "binding_rotation.h"
#include "scheduler.h"
#include <windows.h>
#include <string.h>
#include <math.h>
#include "growth_witnesses.inc"
#include "source_witness.h"

static SRWLOCK marker_lock=SRWLOCK_INIT;
static nr_marker_profile policy;
static nr_actor_binding owner;
static nr_marker_event events[NR_MARKER_CAPACITY];
static uint64_t started,account,sequence,acknowledged,last_call;
static uint64_t listener_node,listener_row,seen[NR_MARKER_CAPACITY];
static uint32_t seen_next,current_valid;
static nr_equipment_source current_equipment;
static nr_marker_item current_items[6];
static int enabled,listener_ready,armed,lost;
static volatile LONG growth_arrivals, growth_accepted;
extern void nr_production_log_wait(const char *,int);
static unsigned char *growth_image;
static uint64_t producer_key,growth_sequence,growth_ack,growth_last_call;
static nr_growth_event growth_events[NR_MARKER_CAPACITY];
static int growth_enabled,growth_lost;

/* The native observation path is executable, but its relationship to final
 * eligible enemy settlement remains unverified. This is a compiled boundary,
 * not a client/profile boolean. No candidate pulse is currently a game kill. */
#define NR_MARKER_KILL_SEMANTICS_VERIFIED 0

static uint32_t word(const unsigned char *p){uint32_t value;memcpy(&value,p,4);return value;}
static int copy(void *out,uint64_t at,size_t size) {
    if(at<0x10000 || at>=0x800000000000ULL || size>0x800000000000ULL-at)return 0;
    __try {memcpy(out,(const void*)(uintptr_t)at,size);return 1;} __except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
static int listener_current(const nr_actor_binding *actor,uint64_t expected_node,uint64_t expected_row) {
    uint64_t at=0,next=0,row=0;uint32_t count=0,matches=0;int32_t id=0,source=0;
    if(!copy(&at,(uint64_t)(uintptr_t)actor->container+8,8))return 0;
    while(at && count++<4096) {
        if(!copy(&next,at+0x38,8) || next==at)return 0;
        if(growth_enabled && (!copy(&id,at+8,4) || id==policy.listener && at!=expected_node))return 0;
        if(at==expected_node) {
            if(!copy(&row,at,8) || !copy(&id,at+8,4) || !copy(&source,at+0x78,4) || row!=expected_row || id!=policy.listener || source!=policy.source)return 0;
            matches++;
        }
        at=next;
    }
    return !at && matches==1;
}
static int neutral(const unsigned char *row,int listener) {
    const uint32_t rates[]={16,20,24,56,60,64,68,476};uint32_t i;float lifetime;
    for(i=0;i<sizeof(rates)/sizeof(rates[0]);i++)if(word(row+rates[i])!=0x3f800000)return 0;
    for(i=0;i<3;i++)if((int32_t)word(row+292+i*4)!=-1)return 0;
    if((int32_t)word(row+260)!=-1 || (int32_t)word(row+780)!=(listener?policy.pulse:-1))return 0;
    memcpy(&lifetime,row+8,4);
    return isfinite(lifetime) && (listener?lifetime==-1.0f:lifetime>0.0f && lifetime<=0.1f);
}
NR_API int nr_marker_begin(void *module,const nr_marker_profile *input) {
    (void)module;
    if(enabled || !input || input->magic!=NR_MARKER_MAGIC || input->abi!=1 || input->image_size!=0x7c5d600 ||
       input->pe_timestamp!=0x69e0dc2a || input->listener<=0 || input->pulse<=0 || input->listener==input->pulse ||
       input->source!=16 || input->reserved)return NR_UNSUPPORTED;
    policy=*input;
    if(!neutral(policy.listener_row,1) || !neutral(policy.pulse_row,0)){memset(&policy,0,sizeof(policy));return NR_UNSUPPORTED;}
    enabled=1;return NR_PENDING;
}
typedef uint32_t (WINAPI *nr_reward_kill_route_fn)(uintptr_t);
static nr_reward_kill_route_fn reward_kill_route;
NR_API int nr_growth_begin(void *module) {
    uint32_t i;uint16_t state;HMODULE producer=NULL;
    if(!enabled || growth_enabled || !module)return NR_UNSUPPORTED;
    memcpy(&state,policy.listener_row+0x156,2);
    if(state!=199 || (int32_t)word(policy.listener_row+0x104)!=-1 ||
       (int32_t)word(policy.listener_row+0x30c)!=policy.pulse)return NR_UNSUPPORTED;
    for(i=0;i<sizeof(growth_anchors)/sizeof(growth_anchors[0]);i++)
        if(!nr_source_matches(module,growth_anchors[i].rva,growth_anchors[i].bytes,growth_anchors[i].size))return NR_UNSUPPORTED;
    if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_PIN,
        (LPCWSTR)(uintptr_t)&nr_growth_begin,&producer))return NR_UNSUPPORTED;
    {HMODULE rewards=GetModuleHandleW(L"NightembersRewards.dll");
     if(rewards)reward_kill_route=(nr_reward_kill_route_fn)(uintptr_t)GetProcAddress(rewards,"NightembersGrowthKillRoute");}
    producer_key=(uint64_t)(uintptr_t)producer;growth_image=module;growth_enabled=1;return NR_PENDING;
}
void nr_marker_set_ready(int ready) {
    if(!enabled)return;
    AcquireSRWLockExclusive(&marker_lock);armed=ready && listener_ready && !lost;ReleaseSRWLockExclusive(&marker_lock);
}
void nr_marker_items_pending(const nr_actor_binding *current) {
    AcquireSRWLockExclusive(&marker_lock);
    if(!current || !enabled || !growth_enabled || !listener_ready || lost || growth_lost ||
       owner.key!=current->key || owner.epoch!=current->epoch || owner.actor!=current->actor ||
       owner.container!=current->container || owner.game_thread_id!=current->game_thread_id)
        armed=0;
    ReleaseSRWLockExclusive(&marker_lock);
}
#include "growth_pulse_watch.inc"
static int growth_equipment_read(int status,const nr_marker_event *event);
int nr_marker_new_run(const nr_actor_binding *current) {
    uint64_t loaded;unsigned char row[1024];
    if(enabled && listener_ready && owner.container==current->container &&
       (nr_provider_effect_row(policy.pulse,&loaded,row)!=NR_APPLIED || memcmp(row,policy.pulse_row,1024) ||
        nr_route_remove_loaded_effect(current,policy.pulse,policy.source,loaded)!=NR_APPLIED))return NR_STALE;
    AcquireSRWLockExclusive(&marker_lock);
    memset(&watch,0,sizeof(watch));
    memset(&owner,0,sizeof(owner));armed=listener_ready=lost=growth_lost=current_valid=seen_next=0;
    listener_node=listener_row=sequence=acknowledged=last_call=growth_sequence=growth_ack=growth_last_call=0;
    memset(events,0,sizeof(events));memset(growth_events,0,sizeof(growth_events));memset(seen,0,sizeof(seen));
    memset(current_items,0,sizeof(current_items));memset(&current_equipment,0,sizeof(current_equipment));
    ReleaseSRWLockExclusive(&marker_lock);
    return NR_APPLIED;
}
int nr_marker_rotate_binding(const nr_actor_binding *before,const nr_actor_binding *after,int commit) {
    int result=NR_APPLIED;if(!enabled)return result;
    AcquireSRWLockExclusive(&marker_lock);
    if(!owner.key && !lost && !sequence){ReleaseSRWLockExclusive(&marker_lock);return NR_APPLIED;}
    if(lost || growth_lost || owner.key!=before->key || owner.epoch!=before->epoch || sequence!=acknowledged || growth_sequence!=growth_ack)result=NR_STALE;
    else if(commit) {
        if(before->container!=after->container){listener_ready=0;listener_node=listener_row=0;}
        memset(&watch,0,sizeof(watch));
        owner=*after;sequence=acknowledged=last_call=0;seen_next=current_valid=0;armed=0;
        memset(events,0,sizeof(events));memset(seen,0,sizeof(seen));
        growth_sequence=growth_ack=0;memset(growth_events,0,sizeof(growth_events));
    }
    ReleaseSRWLockExclusive(&marker_lock);return result;
}
int nr_marker_phase(const nr_actor_binding *actor,uint64_t process_started,uint64_t steam_id) {
    unsigned char row[1024];uint64_t address,node_ptr,row_ptr,creation_epoch=0;nr_scalar_field unused={0};int result,valid;
    nr_equipment_source equipment={0};nr_marker_item items[6]={0};
    if(!enabled)return NR_APPLIED;
    if(!actor || !nr_scheduler_on_observed_phase() || !nr_admitted_thread())return NR_UNSUPPORTED;
    if(nr_provider_effect_row(policy.listener,&address,row)!=NR_APPLIED || memcmp(row,policy.listener_row,sizeof(row)) ||
       nr_provider_effect_row(policy.pulse,&address,row)!=NR_APPLIED || memcmp(row,policy.pulse_row,sizeof(row)))return NR_UNSUPPORTED;
    if(!listener_ready) {
        if(nr_route_template_absent(actor,policy.listener)!=NR_APPLIED || nr_route_template_absent(actor,policy.pulse)!=NR_APPLIED)return NR_STALE;
        result=nr_reserve_marker_slot(actor->key,actor->epoch);if(result!=NR_APPLIED && result!=NR_ALREADY_APPLIED)return result;
    }
    result=nr_isolated_upsert(actor,NR_MARKER_SLOT,policy.listener,policy.source,&unused,0);
    if(result!=NR_APPLIED)return result;
    if(nr_isolated_node_identity(actor,NR_MARKER_SLOT,&node_ptr,&row_ptr)!=NR_APPLIED)return NR_STALE;
    int status=NR_UNSUPPORTED,usable=0;
    if(nr_provider_equipment_at_event(&equipment)==NR_APPLIED)
        status=nr_creation_marker_items((uint64_t)(uintptr_t)actor->actor,equipment.handles,items,&creation_epoch);
    valid=status==NR_APPLIED;
    int present=growth_enabled?read_pulse(actor,address):-1;
    if(present==1){
        nr_marker_event view={0};
        view.equipment=equipment;view.creation_epoch=creation_epoch;memcpy(view.items,items,sizeof(items));
        usable=growth_equipment_read(status,&view);
    }
    AcquireSRWLockExclusive(&marker_lock);
    if(listener_ready && (owner.key!=actor->key || owner.epoch!=actor->epoch || started!=process_started || account!=steam_id)){lost=1;armed=0;result=NR_STALE;}
    else {
        owner=*actor;started=process_started;account=steam_id;listener_ready=1;listener_node=node_ptr;listener_row=row_ptr;
        if(growth_enabled)observe_edge(present,GetTickCount64(),&equipment,items,creation_epoch,usable);
        current_valid=(uint32_t)valid;current_equipment=equipment;memcpy(current_items,items,sizeof(items));
    }
    ReleaseSRWLockExclusive(&marker_lock);return result;
}
/* One sample per outcome to distinguish a missed callback, settlement or
 * equipment binding without writing a log entry per defeated enemy. */
extern void nr_production_log_wait(const char *,int);
static void growth_sample(LONG index,const char *name) {
    static volatile LONG sampled_outcomes;
    if(!(InterlockedOr(&sampled_outcomes,1L<<index)&(1L<<index)))nr_production_log_wait(name,1);
}
/* nr_creation_marker_items scans all six slots under one lock, leaving
 * unreadable slots zeroed except for the handle. Only growth can consume
 * a partial snapshot; the reducer intersects it with current ownership. */
static int growth_equipment_read(int status,const nr_marker_event *event) {
    unsigned verified=0;
    if(status==NR_APPLIED)return 1;
    if(!growth_enabled || status!=NR_UNSUPPORTED || !event->creation_epoch)return 0;
    for(unsigned i=0;i<6;i++){
        const nr_marker_item *item=&event->items[i];
        if(item->handle!=event->equipment.handles[i])return 0;
        if(item->handle==UINT32_MAX)continue;
        if(item->creation_id && item->native_version && item->definition)verified++;
    }
    if(verified)growth_sample(6,"growth_partial_equipment");
    return verified!=0;
}
void nr_marker_observe(const nr_lineage_record *call,const nr_effect_point *point) {
    nr_marker_event event={0};nr_actor_binding bound;nr_actor_source actual;nr_provider_sources source;uint64_t process,steam,expected_node,expected_row,loaded;
    unsigned char pulse_row[1024];uint32_t i;int accept;nr_growth_event growth={0};uint64_t successor=0,node=0,parent=0,origin=0;
    if(!enabled || !call || !point || call->entry.kind!=22)return;
    InterlockedIncrement(&watch_callbacks);
    if((int32_t)call->entry.args[1]!=policy.pulse)return;
    AcquireSRWLockShared(&marker_lock);accept=armed;bound=owner;process=started;steam=account;expected_node=listener_node;expected_row=listener_row;ReleaseSRWLockShared(&marker_lock);
    InterlockedIncrement(&growth_arrivals);
    growth_sample(0,"growth_pulse_entered");
    if(!accept){growth_sample(4,"growth_pulse_not_armed");return;}
    if(call->entry.args[2]!=(uint64_t)(uintptr_t)bound.actor){growth_sample(5,"growth_pulse_other_actor");return;}
    if(growth_enabled) {
        uint64_t base=(uint64_t)(uintptr_t)growth_image;
        if(growth_lost || call->state!=NR_CALL_RETURNED || !(call->return_value&255) || !call->entry.stack_readable ||
           call->entry.stack[0]!=base+0x3c8082 || call->entry.args[0]!=(uint64_t)(uintptr_t)bound.actor ||
           call->entry.thread!=bound.game_thread_id || point->source!=16 || (point->status&9)!=9 ||
           !point->local_actor || !nr_route_actor_valid(&bound) ||
           !copy(&successor,call->entry_rsp+0xf0,8) || successor!=base+0x50a1c2 ||
           !copy(&node,call->entry_rsp+0xf8,8) || node!=expected_node ||
           !copy(&parent,call->entry_rsp+0x120,8) || parent!=base+0x668467){growth_sample(1,"growth_pulse_context_rejected");return;}
        if(copy(&origin,call->entry_rsp+0x1b0,8) && (origin==base+0x3de805 || origin==base+0x51dc10)){
            growth.route=origin==base+0x3de805?1U:2U;growth.origin_caller=(uint32_t)(origin-base);
        }else{
            /* NRMA wraps the original settlement to observe defeated spirits. */
            growth.route=reward_kill_route ? reward_kill_route((uintptr_t)bound.actor) : 0;
            if(growth.route!=3 && growth.route!=4){growth_sample(2,"growth_settlement_unmatched");return;}
        }
        growth.listener_node=node;growth.listener_row=expected_row;
        growth.successor_caller=0x50a1c2;growth.growth_caller=0x668467;
    }
    event.call_id=call->call_id;event.parent_id=call->parent_id;event.entered_ms=call->entry.monotonic_ms;event.returned_ms=call->return_ms;
    event.actor_key=bound.key;event.actor_epoch=bound.epoch;event.steam_id=steam;event.thread=call->entry.thread;event.kind=call->entry.kind;event.state=call->state;
    nr_provider_actor_read(&actual);nr_provider_sources_read(&source);
    /* This is a trigger-request receipt, not an acknowledgement that the short
     * pulse remains active. A deferred/expired neutral marker node is not a
     * missing trigger; actual role-output application has separate postflight. */
    if(call->state==NR_CALL_RETURNED && point->local_actor && (point->status&9)==9 && point->effect_id==policy.pulse &&
       nr_provider_effect_row(policy.pulse,&loaded,pulse_row)==NR_APPLIED && !memcmp(pulse_row,policy.pulse_row,sizeof(pulse_row)) &&
       source.process_started==process && source.account_status && source.steam_id==steam && nr_provider_account_now()==steam && GetTickCount64()-source.uptime_ms<2500 &&
       actual.status && actual.actor==(uint64_t)(uintptr_t)bound.actor && actual.epoch==bound.epoch &&
       listener_current(&bound,expected_node,expected_row) &&
       nr_provider_equipment_at_event(&event.equipment)==NR_APPLIED && event.equipment.actor==actual.actor &&
       event.equipment.actor_epoch==actual.epoch &&
       growth_equipment_read(nr_creation_marker_items(actual.actor,event.equipment.handles,event.items,&event.creation_epoch),&event))
        event.equipment_valid=1;
    if(growth_enabled && !event.equipment_valid)growth_sample(3,"growth_equipment_or_binding_unresolved");
    AcquireSRWLockExclusive(&marker_lock);
    if(!armed || owner.epoch!=bound.epoch || account!=steam){growth_sample(7,"growth_pulse_owner_changed");goto done;}
    if(growth_enabled) {
        if(growth_lost || !event.equipment_valid || !call->call_id || call->call_id<=growth_last_call)goto done;
        if(growth_sequence-growth_ack==NR_MARKER_CAPACITY){growth_lost=1;goto done;}
        growth_last_call=call->call_id;growth.context=event;growth.context.sequence=++growth_sequence;
        growth_events[(growth_sequence-1)%NR_MARKER_CAPACITY]=growth;InterlockedIncrement(&growth_accepted);goto done;
    }
    for(i=0;i<NR_MARKER_CAPACITY;i++)if(seen[i]==call->call_id)goto done;
    if(!call->call_id || sequence-acknowledged==NR_MARKER_CAPACITY){lost=1;armed=0;goto done;}
    last_call=call->call_id;seen[seen_next++%NR_MARKER_CAPACITY]=last_call;event.sequence=++sequence;events[(sequence-1)%NR_MARKER_CAPACITY]=event;
    if(!event.equipment_valid){lost=1;armed=0;}
done:ReleaseSRWLockExclusive(&marker_lock);
}
NR_API int nr_marker_read(uint64_t after,nr_marker_packet *out) {
    uint64_t i;if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;out->read_ms=GetTickCount64();
    AcquireSRWLockShared(&marker_lock);out->enabled=(uint32_t)enabled;out->listener_ready=(uint32_t)listener_ready;
    out->semantic_ready=NR_MARKER_KILL_SEMANTICS_VERIFIED;out->lost=(uint32_t)lost;out->listener=policy.listener;out->pulse=policy.pulse;
    out->process_started=started;out->actor_key=owner.key;out->actor_epoch=owner.epoch;
    out->first_sequence=acknowledged+1;out->last_sequence=sequence;out->acknowledged=acknowledged;
    out->current_valid=current_valid;out->current_equipment=current_equipment;memcpy(out->current_items,current_items,sizeof(current_items));
    if(after!=UINT64_MAX)for(i=after>acknowledged?after+1:acknowledged+1;i<=sequence && out->count<4;i++)out->records[out->count++]=events[(i-1)%NR_MARKER_CAPACITY];
    ReleaseSRWLockShared(&marker_lock);return NR_APPLIED;
}
int nr_marker_witness(uint64_t process,uint64_t epoch,uint64_t seq,uint64_t call,nr_marker_event *out) {
    nr_marker_event e;int result=NR_STALE;if(!out || !seq)return NR_UNSUPPORTED;
    AcquireSRWLockShared(&marker_lock);e=growth_enabled?growth_events[(seq-1)%NR_MARKER_CAPACITY].context:events[(seq-1)%NR_MARKER_CAPACITY];
    if(enabled && armed && !lost && current_valid && process==started && epoch==owner.epoch && e.sequence==seq &&
       e.call_id==call && e.equipment_valid && e.kind==22 && e.state==NR_CALL_RETURNED){*out=e;result=NR_APPLIED;}
    ReleaseSRWLockShared(&marker_lock);return result;
}
NR_API int nr_growth_read(uint64_t after,nr_growth_packet *out) {
    uint64_t i;if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;out->read_ms=GetTickCount64();
    /* Report counts away from the event callback. No inference from combat animations. */
    {
        static volatile LONG reported_in,reported_out,reported_edges;
        report_watch(out->read_ms);
        LONG edges=InterlockedCompareExchange(&observed_edges,0,0);
        if(InterlockedExchange(&reported_edges,edges)!=edges)nr_production_log_wait("growth_pulses_recovered",edges);
        LONG arrivals=InterlockedCompareExchange(&growth_arrivals,0,0);
        LONG accepted=InterlockedCompareExchange(&growth_accepted,0,0);
        if(InterlockedExchange(&reported_in,arrivals)!=arrivals)nr_production_log_wait("growth_pulses_seen",arrivals);
        if(InterlockedExchange(&reported_out,accepted)!=accepted)nr_production_log_wait("growth_pulses_accepted",accepted);
    }
    AcquireSRWLockShared(&marker_lock);out->enabled=(uint32_t)growth_enabled;out->ready=(uint32_t)(growth_enabled && armed && !growth_lost);
    out->lost=(uint32_t)growth_lost;out->listener=policy.listener;out->pulse=policy.pulse;out->process_started=started;
    out->producer_key=producer_key;out->actor_key=owner.key;out->actor_epoch=owner.epoch;out->first_sequence=growth_ack+1;
    out->last_sequence=growth_sequence;out->acknowledged=growth_ack;
    if(after!=UINT64_MAX)for(i=after>growth_ack?after+1:growth_ack+1;i<=growth_sequence && out->count<4;i++)out->records[out->count++]=growth_events[(i-1)%NR_MARKER_CAPACITY];
    ReleaseSRWLockShared(&marker_lock);return NR_APPLIED;
}
NR_API int nr_growth_acknowledge(const nr_growth_ack *input) {
    int result=NR_STALE;if(!input)return NR_UNSUPPORTED;AcquireSRWLockExclusive(&marker_lock);
    if(growth_enabled && input->process_started==started && input->producer_key==producer_key && input->actor_epoch==owner.epoch &&
       input->expected_ack==growth_ack && input->consumed>=growth_ack && input->consumed<=growth_sequence){growth_ack=input->consumed;result=NR_APPLIED;}
    ReleaseSRWLockExclusive(&marker_lock);return result;
}
NR_API int nr_marker_acknowledge(const nr_marker_ack *input) {
    int result=NR_STALE;if(!input)return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&marker_lock);
    if(input->process_started==started && input->actor_epoch==owner.epoch && input->expected_ack==acknowledged && input->consumed>=acknowledged && input->consumed<=sequence) {
        acknowledged=input->consumed;result=NR_APPLIED;
    }
    ReleaseSRWLockExclusive(&marker_lock);return result;
}
