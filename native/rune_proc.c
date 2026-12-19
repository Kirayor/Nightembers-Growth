#define NR_BUILD
#include "rune_proc.h"
#include "rune_balance.h"
#include "provider_sources.h"
#include "production_host.h"
#include "scheduler.h"
#include "rune_proc_witnesses.inc"
#include "source_witness.h"
#include <windows.h>
#include <string.h>
#include <stdio.h>
static SRWLOCK lock=SRWLOCK_INIT;
static unsigned char *image;static nr_rune_proc_profile policy;static nr_actor_binding owner;
static uint64_t started,steam,sequence,acknowledged,last_call;
static int enabled,ready,listener_ready,installed,owned_marker,lost;
static uint32_t balance_status;static int32_t balance;
static nr_rune_proc_event events[NR_RUNE_PROC_CAPACITY];
typedef struct result_entry {uint64_t ticket;int claimed,complete;nr_rune_proc_action action;int32_t actual;} result_entry;
static result_entry outcomes[NR_RUNE_PROC_CAPACITY];
/* The game may rebuild 9600206 from the loaded template on death.
 * A surviving template is only observed. Never remove or overwrite it
 * unless the private slot still verifies its ownership. */
static uint64_t last_private_row,observed_row;
static int copy(void *out,uint64_t at,size_t n) {
    if(at<0x10000 || at>=0x800000000000ULL || n>0x800000000000ULL-at)return 0;
    __try{memcpy(out,(void*)(uintptr_t)at,n);return 1;}__except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
static uint32_t word(const void *p){uint32_t v;memcpy(&v,p,4);return v;}
static int eligible(const nr_marker_item items[6]) {
    uint32_t i,j;for(i=0;i<6;i++)if(items[i].domain_key && items[i].domain_revision)
        for(j=0;j<3;j++)if(items[i].attachments[j]==9870028)return 1;
    return 0;
}
static int retained_listener(const nr_actor_binding *a,uint64_t *node) {
    uint64_t at,next,row,found=0;int32_t id,source;unsigned char data[1024];
    if(!observed_row || !copy(&at,(uint64_t)(uintptr_t)a->container+8,8))return 0;
    for(unsigned n=0;at && n<4096;n++,at=next) {
        if(!copy(&next,at+0x38,8) || next==at || !copy(&id,at+8,4))return 0;
        if(id!=(int32_t)policy.listener)continue;
        if(found || !copy(&source,at+0x78,4) || source!=16 || !copy(&row,at,8) ||
           row!=observed_row || !copy(data,row,1024) || memcmp(data,policy.rows[0],1024))return 0;
        found=at;
    }
    if(at || !found)return 0;
    *node=found;return 1;
}
static int listener_current(const nr_actor_binding *a,uint64_t *node) {
    unsigned char raw[1024];uint64_t row;
    if(observed_row)return retained_listener(a,node);
    return installed && nr_isolated_snapshot(a,NR_RUNE_PROC_SLOT,raw)==NR_APPLIED && !memcmp(raw,policy.rows[0],1024) &&
        nr_isolated_node_identity(a,NR_RUNE_PROC_SLOT,node,&row)==NR_APPLIED;
}
NR_API int nr_rune_proc_begin(void *module,const nr_rune_proc_profile *p) {
    uint32_t i;uint16_t state;float life;
    if(enabled || !module || !p || p->magic!=0x4e525250 || p->abi!=1 || p->image_size!=0x7c5d600 || p->pe_timestamp!=0x69e0dc2a ||
       p->source!=16 || p->reserved || p->listener!=9600206 || p->marker!=9600207)return NR_UNSUPPORTED;
    memcpy(&state,p->rows[0]+0x156,2);memcpy(&life,p->rows[0]+8,4);
    if(state!=2103 || life!=-1 || word(p->rows[0]+0x12c)!=p->marker)return NR_UNSUPPORTED;
    memcpy(&state,p->rows[1]+0x156,2);memcpy(&life,p->rows[1]+8,4);
    if(state || life!=0 || (int32_t)word(p->rows[1]+0x124)!=-1 || (int32_t)word(p->rows[1]+0x128)!=-1 ||
       (int32_t)word(p->rows[1]+0x12c)!=-1)return NR_UNSUPPORTED;
    for(i=0;i<sizeof(rune_proc_anchors)/sizeof(rune_proc_anchors[0]);i++)
        if(!nr_source_matches(module,rune_proc_anchors[i].rva,rune_proc_anchors[i].bytes,rune_proc_anchors[i].size))return NR_UNSUPPORTED;
    image=module;policy=*p;enabled=1;return NR_PENDING;
}
void nr_rune_proc_set_ready(int value) {
    if(!enabled)return;AcquireSRWLockExclusive(&lock);ready=value && listener_ready && !lost;ReleaseSRWLockExclusive(&lock);
}
int nr_rune_proc_rotate_binding(const nr_actor_binding *before,const nr_actor_binding *after,int commit) {
    int result=NR_APPLIED;if(!enabled || !owner.key)return result;AcquireSRWLockExclusive(&lock);
    if(lost || owner.key!=before->key || owner.epoch!=before->epoch || sequence!=acknowledged)result=NR_STALE;
    else if(commit) {
        owner=*after;observed_row=0;sequence=acknowledged=last_call=0;ready=listener_ready=balance_status=0;
        if(before->container!=after->container)installed=owned_marker=0;
        memset(events,0,sizeof(events));memset(outcomes,0,sizeof(outcomes));
    }
    ReleaseSRWLockExclusive(&lock);return result;
}
int nr_rune_proc_new_run(const nr_actor_binding *current) {
    uint64_t loaded;unsigned char row[1024];
    if(enabled && owned_marker && owner.container==current->container &&
       (nr_provider_effect_row((int32_t)policy.marker,&loaded,row)!=NR_APPLIED || memcmp(row,policy.rows[1],1024) ||
        nr_route_remove_loaded_effect(current,(int32_t)policy.marker,16,loaded)!=NR_APPLIED))return NR_STALE;
    AcquireSRWLockExclusive(&lock);memset(&owner,0,sizeof(owner));ready=listener_ready=installed=owned_marker=lost=0;
    last_private_row=observed_row=0;
    sequence=acknowledged=last_call=balance_status=0;balance=0;memset(events,0,sizeof(events));memset(outcomes,0,sizeof(outcomes));
    ReleaseSRWLockExclusive(&lock);
    return NR_APPLIED;
}
extern void nr_production_log_wait(const char *,int);
/* Phase diagnostics only. Never write files from the attack callback. */
static void phase_note(unsigned reason) {
    static uint64_t reported_epoch;
    static unsigned reported;
    static const char *const names[]={"rune_unequipped","rune_actor","rune_equipment","rune_rows",
        "rune_effect_list","rune_listener_identity","rune_slot","rune_install","rune_readback",
        "rune_wait_balance","rune_listening","rune_uninstall","rune_duplicate","rune_source_read",
        "rune_source_mismatch","rune_foreign_row","rune_restored_template","rune_retained_private"};
    if(reported_epoch==owner.epoch && reported==reason)return;
    reported_epoch=owner.epoch;reported=reason;
    nr_production_log_wait(names[reason],(int)owner.epoch);
}
static int phase_unavailable(unsigned reason) {
    phase_note(reason);
    AcquireSRWLockExclusive(&lock);ready=listener_ready=balance_status=0;ReleaseSRWLockExclusive(&lock);return NR_STALE;
}
int nr_rune_proc_phase(const nr_actor_binding *a,uint64_t process,uint64_t account) {
    nr_equipment_source gear;nr_marker_item items[6];uint64_t epoch,at,next,loaded[2],owned_node=0,candidate=0,row=0;
    unsigned char raw[1024];uint32_t i,walked=0,bits=0;int32_t id,source;nr_scalar_field empty={0};int carry,have_balance;
    if(!enabled)return NR_APPLIED;
    if(!a || !nr_scheduler_on_observed_phase() || !nr_admitted_thread() || !nr_route_actor_valid(a) || nr_provider_account_now()!=account)return phase_unavailable(1);
    if(owner.key && (owner.key!=a->key || owner.epoch!=a->epoch))return phase_unavailable(1);
    owner=*a;started=process;steam=account;
    if(nr_provider_equipment_at_event(&gear)!=NR_APPLIED || gear.actor!=(uint64_t)(uintptr_t)a->actor || gear.actor_epoch!=a->epoch ||
       nr_creation_marker_items(gear.actor,gear.handles,items,&epoch)!=NR_APPLIED)return phase_unavailable(2);
    carry=eligible(items);
    if(!carry && !installed && !owned_marker){(void)phase_unavailable(0);return NR_APPLIED;}
    for(i=0;i<2;i++)if(nr_provider_effect_row(9600206+(int32_t)i,loaded+i,raw)!=NR_APPLIED || memcmp(raw,policy.rows[i],1024))return phase_unavailable(3);
    if(!copy(&at,(uint64_t)(uintptr_t)a->container+8,8))return phase_unavailable(4);
    while(at && walked++<4096) {
        if(!copy(&next,at+0x38,8) || next==at || !copy(&id,at+8,4))return phase_unavailable(4);
        /* Only 9600206 is persistent. A zero-life pulse (9600207) left by
         * the old actor is neither readiness evidence nor an attack. The
         * callback independently verifies the pulse, caller, gear and balance. */
        if(id==(int32_t)policy.listener) {
            if(candidate)return phase_unavailable(12);
            if(!copy(&source,at+0x78,4))return phase_unavailable(13);
            if(source!=16)return phase_unavailable(14);
            candidate=at;
        }
        at=next;
    }
    if(at)return phase_unavailable(4);
    observed_row=0;
    if(candidate) {
        if(listener_current(a,&owned_node) && owned_node==candidate) {
            if(!copy(&last_private_row,candidate,8))return phase_unavailable(5);
        } else {
            /* Require a prior verified install in THIS run and the exact
             * immutable row, not just an effect ID or equal-looking bytes. */
            if(!last_private_row || !copy(&row,candidate,8) ||
               (row!=loaded[0] && row!=last_private_row) ||
               !copy(raw,row,1024) || memcmp(raw,policy.rows[0],1024))return phase_unavailable(15);
            observed_row=row;owned_node=candidate;
        }
    }
    if(!carry) {
        if(installed && !observed_row && nr_isolated_remove(a,NR_RUNE_PROC_SLOT)!=NR_APPLIED)return phase_unavailable(11);
        installed=0;observed_row=0;
        if(owned_marker && nr_route_remove_loaded_effect(a,9600207,16,loaded[1])==NR_APPLIED)owned_marker=0;
        (void)phase_unavailable(0);return NR_APPLIED;
    }
    if(!owned_node) {
        if(nr_reserve_rune_proc_slot(a->key,a->epoch)!=NR_APPLIED)return phase_unavailable(6);
        if(nr_isolated_upsert(a,NR_RUNE_PROC_SLOT,9600206,16,&empty,0)!=NR_APPLIED)return phase_unavailable(7);
        installed=owned_marker=1;
        if(!listener_current(a,&owned_node) || !copy(&last_private_row,owned_node,8))return phase_unavailable(8);
    }
    /* A phase sample is telemetry. Only the balance captured on the actual
     * attack can authorize an opportunity and debit rechecks it again. */
    have_balance=nr_rune_balance_capture(image,a,&bits)==NR_APPLIED;
    AcquireSRWLockExclusive(&lock);
    balance=have_balance?(int32_t)bits:0;balance_status=(uint32_t)have_balance;listener_ready=1;
    ReleaseSRWLockExclusive(&lock);
    phase_note(!have_balance?9:!observed_row?10:observed_row==loaded[0]?16:17);
    return NR_APPLIED;
}
void nr_rune_proc_observe(const nr_lineage_record *call,const nr_effect_point *point) {
    nr_rune_proc_event event={0};nr_provider_sources source;nr_actor_source actual;uint64_t row,node,origin;unsigned char raw[1024];uint32_t bits;
    if(!enabled || !call || !point || call->entry.kind!=22 || call->state!=NR_CALL_RETURNED || !(call->return_value&255) ||
       !call->entry.stack_readable || call->entry.stack[0]!=(uint64_t)(uintptr_t)image+0x3c7fbf ||
       point->effect_id!=9600207 || point->source!=16 || !point->local_actor || (point->status&15)!=15 ||
       point->matches!=1 || point->row!=point->loaded_row || !owner.key ||
       !copy(&origin,call->entry_rsp+0xe0,8) || origin!=(uint64_t)(uintptr_t)image+0x43ca12)return;
    if(!ready || lost || call->entry.thread!=owner.game_thread_id || call->entry.args[0]!=(uint64_t)(uintptr_t)owner.actor ||
       call->entry.args[2]!=(uint64_t)(uintptr_t)owner.actor || !nr_route_actor_valid(&owner) || !listener_current(&owner,&node))return;
    nr_provider_actor_read(&actual);nr_provider_sources_read(&source);
    if(!actual.status || actual.epoch!=owner.epoch || actual.actor!=(uint64_t)(uintptr_t)owner.actor || source.process_started!=started ||
       !source.account_status || source.steam_id!=steam || nr_provider_account_now()!=steam || GetTickCount64()-source.uptime_ms>=2500 ||
       nr_provider_effect_row(9600207,&row,raw)!=NR_APPLIED || row!=point->row || memcmp(raw,policy.rows[1],1024))return;
    event.context.call_id=call->call_id;event.context.parent_id=call->parent_id;event.context.entered_ms=call->entry.monotonic_ms;
    event.context.returned_ms=call->return_ms;event.context.actor_key=owner.key;event.context.actor_epoch=owner.epoch;event.context.steam_id=steam;
    event.context.thread=call->entry.thread;event.context.kind=22;event.context.state=call->state;
    event.context.equipment_valid=(uint32_t)(nr_provider_equipment_at_event(&event.context.equipment)==NR_APPLIED &&
        event.context.equipment.actor==actual.actor && event.context.equipment.actor_epoch==actual.epoch &&
        nr_creation_marker_items(actual.actor,event.context.equipment.handles,event.context.items,&event.context.creation_epoch)==NR_APPLIED);
    if(!event.context.equipment_valid || !eligible(event.context.items) || nr_rune_balance_at_event(image,&owner,&bits)!=NR_APPLIED)return;
    event.balance_status=1;event.balance=(int32_t)bits;event.listener_node=node;event.marker_node=point->node;event.marker_row=point->row;
    AcquireSRWLockExclusive(&lock);
    if(!ready || lost || !call->call_id || call->call_id<=last_call)goto done;
    if(sequence-acknowledged==NR_RUNE_PROC_CAPACITY){lost=1;ready=0;goto done;}
    last_call=call->call_id;event.context.sequence=++sequence;events[(sequence-1)%NR_RUNE_PROC_CAPACITY]=event;
    memset(outcomes+(sequence-1)%NR_RUNE_PROC_CAPACITY,0,sizeof(outcomes[0]));
done:ReleaseSRWLockExclusive(&lock);
}
NR_API int nr_rune_proc_read(uint64_t after,nr_rune_proc_packet *out) {
    uint64_t i;if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;out->read_ms=GetTickCount64();
    AcquireSRWLockShared(&lock);out->enabled=(uint32_t)enabled;out->ready=(uint32_t)ready;out->lost=(uint32_t)lost;
    out->listener=policy.listener;out->marker=policy.marker;out->process_started=started;out->actor_key=owner.key;out->actor_epoch=owner.epoch;
    out->first_sequence=acknowledged+1;out->last_sequence=sequence;out->acknowledged=acknowledged;out->balance_status=balance_status;out->balance=balance;
    if(after!=UINT64_MAX)for(i=after>acknowledged?after+1:acknowledged+1;i<=sequence && out->count<4;i++)out->records[out->count++]=events[(i-1)%NR_RUNE_PROC_CAPACITY];
    ReleaseSRWLockShared(&lock);return NR_APPLIED;
}
NR_API int nr_rune_proc_acknowledge(const nr_marker_ack *q) {
    int result=NR_STALE;if(!q)return NR_UNSUPPORTED;AcquireSRWLockExclusive(&lock);
    if(q->process_started==started && q->actor_epoch==owner.epoch && q->expected_ack==acknowledged && q->consumed>=acknowledged && q->consumed<=sequence)
        {acknowledged=q->consumed;result=NR_APPLIED;}
    ReleaseSRWLockExclusive(&lock);return result;
}
int nr_rune_proc_apply(const nr_actor_binding *a,const nr_operation *op) {
    nr_rune_proc_action action;nr_rune_proc_event event;nr_equipment_source gear;nr_marker_item items[6];uint64_t epoch;
    nr_production_claim scope;result_entry *record;uint32_t current;int result;int32_t actual;
    if(!enabled || !a || !op || op->kind!=NR_RESOURCE_DELTA || op->payload_size!=sizeof(action))return NR_UNSUPPORTED;
    memcpy(&action,op->payload,sizeof(action));
    if(action.abi!=3 || action.before<2000 || action.before>999999999 || action.delta!=-2000 || action.after!=action.before-2000 ||
       !action.sequence || !action.call_id || !nr_admitted_thread() || !nr_route_actor_valid(a))return NR_UNSUPPORTED;
    AcquireSRWLockShared(&lock);event=events[(action.sequence-1)%NR_RUNE_PROC_CAPACITY];
    result=ready && !lost && started==action.process_started && owner.key==a->key && owner.epoch==a->epoch && action.actor_epoch==a->epoch &&
        event.context.sequence==action.sequence && event.context.call_id==action.call_id && event.context.actor_key==a->key && event.context.actor_epoch==a->epoch &&
        event.balance_status && event.balance==action.before && GetTickCount64()-event.context.returned_ms<2500;
    ReleaseSRWLockShared(&lock);if(!result || nr_provider_account_now()!=steam)return NR_STALE;
    scope.process_started=started;scope.actor_key=a->key;scope.actor_epoch=a->epoch;scope.steam_id=steam;
    if(nr_production_scope_ready(&scope)!=NR_APPLIED || nr_provider_equipment_at_event(&gear)!=NR_APPLIED ||
       gear.actor!=(uint64_t)(uintptr_t)a->actor || gear.actor_epoch!=a->epoch ||
       memcmp(gear.handles,event.context.equipment.handles,sizeof(gear.handles)) ||
       memcmp(gear.selected_slots,event.context.equipment.selected_slots,sizeof(gear.selected_slots)) ||
       nr_creation_marker_items(gear.actor,gear.handles,items,&epoch)!=NR_APPLIED || epoch!=event.context.creation_epoch ||
       memcmp(items,event.context.items,sizeof(items)) || nr_rune_balance_at_event(image,a,&current)!=NR_APPLIED || (int32_t)current!=action.before)return NR_STALE;
    record=outcomes+(action.sequence-1)%NR_RUNE_PROC_CAPACITY;AcquireSRWLockExclusive(&lock);
    if(record->claimed){ReleaseSRWLockExclusive(&lock);return NR_UNCERTAIN;}
    record->claimed=1;record->ticket=op->ticket;record->action=action;ReleaseSRWLockExclusive(&lock);
    result=nr_rune_balance_debit(image,a,action.before,action.after,&actual);
    if(result!=NR_APPLIED)return result==NR_STALE?NR_STALE:NR_UNCERTAIN;
    AcquireSRWLockExclusive(&lock);record->actual=actual;record->complete=1;balance=actual;balance_status=1;ReleaseSRWLockExclusive(&lock);return NR_APPLIED;
}
int nr_rune_proc_receipt(const nr_actor_binding *a,const nr_operation *op,char *out,size_t capacity,uint32_t *size) {
    nr_rune_proc_action action;result_entry value;int written;
    if(!enabled || !a || !op || op->payload_size!=sizeof(action))return 0;memcpy(&action,op->payload,sizeof(action));
    if(action.abi!=3 || !action.sequence || !nr_route_actor_valid(a))return 0;
    AcquireSRWLockShared(&lock);value=outcomes[(action.sequence-1)%NR_RUNE_PROC_CAPACITY];ReleaseSRWLockShared(&lock);
    if(!value.complete || value.ticket!=op->ticket || memcmp(&value.action,&action,sizeof(action)))return 0;
    if(!out)return 1;
    written=sprintf_s(out,capacity,"{\"native_rune_proc\":true,\"call_id\":%llu,\"resource\":\"runes\",\"before\":%d,\"after\":%d,\"delta\":-2000}",
        action.call_id,action.before,value.actual);
    if(written<=0)return 0;if(size)*size=(uint32_t)written;return 1;
}
