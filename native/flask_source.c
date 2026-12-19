#define NR_BUILD
#include "flask_source.h"
#include "binding_rotation.h"
#include "properties.h"
#include "production_host.h"
#include "scheduler.h"
#include "flask_route.inc"
#include "source_witness.h"
#include <windows.h>
#include <string.h>
#include <math.h>
#include <stdio.h>
typedef unsigned char (*query_fn)(void*,uint32_t);
typedef unsigned char (*accumulate_fn)(void*,uint32_t,int32_t);
static const uint32_t states[7]={2,5,6,116,260,436,437};
static SRWLOCK lock=SRWLOCK_INIT;
static unsigned char *base;static int enabled,ready,lost;
static nr_actor_binding owner;static uint64_t process,account,sequence,acknowledged,last_burst;
static nr_ailment_snapshot current;
/* Same local-effect query used by the game's flask script and the reward runtime. */
static query_fn has_effect;
static int previous_flask_mark=-1;
enum { FLASK_MARK=7010299, FLASK_APPLY=22, FLASK_MARK_RISE=31 };
static nr_flask_event events[NR_FLASK_CAPACITY];
typedef struct action_result {uint64_t ticket,sequence;uint32_t claimed,complete;nr_flask_action action;nr_ailment_snapshot before,after;} action_result;
static action_result outcomes[NR_FLASK_CAPACITY][8];
static int copy(void *out,const void *at,size_t size) {
    __try {memcpy(out,at,size);return 1;} __except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
static int capture(const nr_actor_binding*,nr_ailment_snapshot*);
#include "flask_effect_rows.inc"
static int capture(const nr_actor_binding *a,nr_ailment_snapshot *out) {
    uint64_t modules=0,resist=0,manager=0,vt=0,again=0;uint32_t i;nr_property_snapshot properties;
    memset(out,0,sizeof(*out));out->uptime_ms=GetTickCount64();
    if(!a || !nr_route_actor_valid(a))return NR_STALE;
    if(nr_properties_capture(a,&properties)==NR_APPLIED && properties.values[2].status && properties.values[2].format==NR_S32 &&
       (int32_t)properties.values[2].bits>=0){out->fp_status=1;out->fp=(int32_t)properties.values[2].bits;}
    if(!copy(&modules,(unsigned char*)a->actor+0x1b8,8) || !modules || !copy(&resist,(void*)(uintptr_t)(modules+0x20),8) || !resist ||
       !copy(&vt,(void*)(uintptr_t)resist,8) || vt!=(uint64_t)(uintptr_t)(base+0x2c113c8) ||
       !copy(&manager,(unsigned char*)a->actor+0x190,8) || manager!=(uint64_t)(uintptr_t)a->container)return NR_APPLIED;
    out->module=resist;
    for(i=0;i<7;i++) {
        nr_ailment_value *v=&out->values[i];
        if(copy(&v->threshold,(void*)(uintptr_t)(resist+0x2c+i*4),4) && copy(&v->remaining,(void*)(uintptr_t)(resist+0x10+i*4),4) &&
           copy(&v->triggers,(void*)(uintptr_t)(resist+0x64+i*4),4))v->status|=1;
        __try {v->active=((query_fn)(base+0x508e20))((void*)(uintptr_t)manager,states[i])!=0;v->status|=2;}
        __except(EXCEPTION_EXECUTE_HANDLER){}
        __try {v->immune=((query_fn)(base+0x509790))((void*)(uintptr_t)manager,i)!=0;v->status|=4;}
        __except(EXCEPTION_EXECUTE_HANDLER){}
    }
    if(!copy(&again,(void*)(uintptr_t)(modules+0x20),8) || again!=resist || !nr_route_actor_valid(a))return NR_STALE;
    return NR_APPLIED;
}
NR_API int nr_flask_begin(void *module) {
    uint32_t i;
    if(enabled || !module)return NR_UNSUPPORTED;
    for(i=0;i<sizeof(flask_anchors)/sizeof(flask_anchors[0]);i++)
        if(!nr_source_matches(module,flask_anchors[i].rva,flask_anchors[i].bytes,flask_anchors[i].size))return NR_UNSUPPORTED;
    static const unsigned char has_effect_prefix[] = {
        0x48,0x8b,0x41,0x08,0x48,0x85,0xc0,0x74,0x17,0xf7,0x40,0x68,0x03,0x00,0x0c,0x80,
        0x75,0x05,0x39,0x50,0x08,0x74,0x06,0x48,0x8b,0x40,0x38,0xeb,0xe7,0xb0,0x01,0xc3,0xc3
    };
    base=module;
    if(nr_source_matches(base,0x508df0,has_effect_prefix,sizeof(has_effect_prefix)))
        has_effect=(query_fn)(base+0x508df0);
    enabled=1;return NR_PENDING;
}
void nr_flask_set_ready(int value) {
    if(!enabled)return;AcquireSRWLockExclusive(&lock);ready=value && !lost;
    if(!ready)previous_flask_mark=-1;
    ReleaseSRWLockExclusive(&lock);
}
int nr_flask_rotate_binding(const nr_actor_binding *before,const nr_actor_binding *after,int commit) {
    int result=NR_APPLIED;if(!enabled)return result;
    AcquireSRWLockExclusive(&lock);
    if(!owner.key && !lost && !sequence){ReleaseSRWLockExclusive(&lock);return NR_APPLIED;}
    if(lost || owner.key!=before->key || owner.epoch!=before->epoch || sequence!=acknowledged)result=NR_STALE;
    else if(commit) {
        flask_local_cursor=0;previous_flask_mark=-1;owner=*after;sequence=acknowledged=0;ready=0;memset(events,0,sizeof(events));memset(outcomes,0,sizeof(outcomes));memset(&current,0,sizeof(current));
        /* Same current actor graph: preserve the native 200ms notification
         * burst fence across the temporary unavailable interval. */
    }
    ReleaseSRWLockExclusive(&lock);return result;
}
void nr_flask_new_run(void) {
    AcquireSRWLockExclusive(&lock);memset(&owner,0,sizeof(owner));ready=lost=0;
    flask_local_cursor=0;memset(row_watches,0,sizeof(row_watches));previous_flask_mark=-1;sequence=acknowledged=last_burst=0;memset(events,0,sizeof(events));memset(outcomes,0,sizeof(outcomes));memset(&current,0,sizeof(current));
    ReleaseSRWLockExclusive(&lock);
}
static void record_flask(const nr_actor_binding *bound,uint64_t started,uint64_t steam,
                         nr_marker_event context,const nr_ailment_snapshot *sample) {
    nr_flask_event event={0};
    event.context=context;
    event.context.actor_key=bound->key;event.context.actor_epoch=bound->epoch;
    event.context.steam_id=steam;event.context.thread=bound->game_thread_id;
    event.context.state=NR_CALL_RETURNED;
    if(sample)event.observation=*sample;
    else if(capture(bound,&event.observation)!=NR_APPLIED)return;
    event.context.equipment_valid=(uint32_t)(nr_provider_equipment_at_event(&event.context.equipment)==NR_APPLIED &&
        event.context.equipment.actor==(uint64_t)(uintptr_t)bound->actor && event.context.equipment.actor_epoch==bound->epoch &&
        nr_creation_marker_items(event.context.equipment.actor,event.context.equipment.handles,event.context.items,&event.context.creation_epoch)==NR_APPLIED);
    AcquireSRWLockExclusive(&lock);
    if(!ready || owner.key!=bound->key || owner.epoch!=bound->epoch || process!=started || account!=steam)goto done;
    /* A single use can reach both observers and pulse on adjacent frames. */
    if(last_burst && ((context.kind==FLASK_APPLY && previous_flask_mark==1) || context.returned_ms<=last_burst || context.returned_ms-last_burst<200))goto done;
    if(sequence-acknowledged==NR_FLASK_CAPACITY){lost=1;ready=0;goto done;}
    last_burst=context.returned_ms;event.context.sequence=++sequence;
    if(context.kind==FLASK_MARK_RISE)event.context.call_id=(1ULL<<62)|sequence;
    events[(sequence-1)%NR_FLASK_CAPACITY]=event;
    memset(outcomes[(sequence-1)%NR_FLASK_CAPACITY],0,sizeof(outcomes[0]));
done:ReleaseSRWLockExclusive(&lock);
}
int nr_flask_phase(const nr_actor_binding *a,uint64_t started,uint64_t steam) {
    nr_ailment_snapshot value;int result,mark=-1,rising=0;
    if(!enabled)return NR_APPLIED;
    if(!nr_scheduler_on_observed_phase() || !nr_admitted_thread() || !started || !steam)return NR_UNSUPPORTED;
    result=capture(a,&value);if(result!=NR_APPLIED)return result;
    flask_follow_rows(a,&value);
    if(has_effect) {
        __try {mark=has_effect(a->container,FLASK_MARK)!=0;}
        __except(EXCEPTION_EXECUTE_HANDLER){mark=-1;}
    }
    AcquireSRWLockExclusive(&lock);
    if(owner.key && (owner.key!=a->key || owner.epoch!=a->epoch || process!=started || account!=steam)){lost=1;ready=0;result=NR_STALE;}
    else {owner=*a;process=started;account=steam;current=value;
        if(mark>=0) {
            rising=ready && previous_flask_mark==0 && mark;
            previous_flask_mark=mark;
        }
    }
    ReleaseSRWLockExclusive(&lock);
    if(rising){
        nr_marker_event context={0};
        context.kind=FLASK_MARK_RISE;context.entered_ms=context.returned_ms=value.uptime_ms;
        record_flask(a,started,steam,context,&value);
    }
    if(result==NR_APPLIED)flask_local_phase(a,&value);
    return result;
}
void nr_flask_observe(const nr_lineage_record *call) {
    nr_marker_event context={0};nr_actor_binding bound;nr_provider_sources source;nr_actor_source actor;
    uint64_t started,steam;int accept;
    if(!enabled || !call || call->entry.kind!=FLASK_APPLY || call->state!=NR_CALL_RETURNED || !call->call_id || !(call->return_value&255) ||
       (int32_t)call->entry.args[1]!=FLASK_MARK)return;
    AcquireSRWLockShared(&lock);accept=ready;bound=owner;started=process;steam=account;ReleaseSRWLockShared(&lock);
    if(!accept || call->entry.args[0]!=(uint64_t)(uintptr_t)bound.actor || call->entry.args[2]!=(uint64_t)(uintptr_t)bound.actor ||
       call->entry.thread!=bound.game_thread_id || !nr_route_actor_valid(&bound))return;
    nr_provider_sources_read(&source);nr_provider_actor_read(&actor);
    if(source.process_started!=started || !source.account_status || source.steam_id!=steam || nr_provider_account_now()!=steam ||
       GetTickCount64()-source.uptime_ms>=2500 || !actor.status || actor.epoch!=bound.epoch || actor.actor!=(uint64_t)(uintptr_t)bound.actor)return;
    context.kind=FLASK_APPLY;context.call_id=call->call_id;context.parent_id=call->parent_id;
    context.entered_ms=call->entry.monotonic_ms;context.returned_ms=call->return_ms;
    record_flask(&bound,started,steam,context,NULL);
}
NR_API int nr_flask_read(uint64_t after,nr_flask_packet *out) {
    uint64_t i;if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;out->read_ms=GetTickCount64();
    AcquireSRWLockShared(&lock);out->enabled=(uint32_t)enabled;out->ready=(uint32_t)ready;out->lost=(uint32_t)lost;
    out->process_started=process;out->actor_key=owner.key;out->actor_epoch=owner.epoch;
    out->first_sequence=acknowledged+1;out->last_sequence=sequence;out->acknowledged=acknowledged;out->current=current;
    if(after!=UINT64_MAX)for(i=after>acknowledged?after+1:acknowledged+1;i<=sequence && out->count<4;i++)out->records[out->count++]=events[(i-1)%NR_FLASK_CAPACITY];
    ReleaseSRWLockShared(&lock);return NR_APPLIED;
}
NR_API int nr_flask_acknowledge(const nr_marker_ack *input) {
    int result=NR_STALE;if(!input)return NR_UNSUPPORTED;AcquireSRWLockExclusive(&lock);
    if(input->process_started==process && input->actor_epoch==owner.epoch && input->expected_ack==acknowledged && input->consumed>=acknowledged && input->consumed<=sequence)
        {acknowledged=input->consumed;result=NR_APPLIED;}
    ReleaseSRWLockExclusive(&lock);return result;
}
int nr_flask_apply(const nr_actor_binding *a,const nr_operation *op) {
    nr_flask_action action;nr_flask_event event;nr_ailment_snapshot before,after;action_result *record;float amount=0;uint32_t index;int result;
    nr_equipment_source equipment;nr_marker_item items[6];uint64_t creation_epoch;nr_production_claim scope;
    if(!enabled || !op || op->payload_size!=sizeof(action))return NR_UNSUPPORTED;memcpy(&action,op->payload,sizeof(action));
    if(action.abi!=2 || action.field>7 || action.reserved || action.active || action.immune || !action.sequence ||
       !nr_admitted_thread() || !nr_route_actor_valid(a))return NR_UNSUPPORTED;
    AcquireSRWLockShared(&lock);event=events[(action.sequence-1)%NR_FLASK_CAPACITY];
    result=ready && !lost && process==action.process_started && owner.key==a->key && owner.epoch==a->epoch && action.actor_epoch==a->epoch &&
        event.context.sequence==action.sequence && event.context.call_id==action.call_id && event.context.equipment_valid &&
        event.context.actor_key==a->key && event.context.actor_epoch==a->epoch && GetTickCount64()-event.context.returned_ms<2500;
    ReleaseSRWLockShared(&lock);if(!result || nr_provider_account_now()!=account)return NR_STALE;
    scope.process_started=process;scope.actor_key=a->key;scope.actor_epoch=a->epoch;scope.steam_id=account;
    if(nr_production_scope_ready(&scope)!=NR_APPLIED || nr_provider_equipment_at_event(&equipment)!=NR_APPLIED ||
       equipment.actor!=(uint64_t)(uintptr_t)a->actor || equipment.actor_epoch!=a->epoch ||
       memcmp(equipment.handles,event.context.equipment.handles,sizeof(equipment.handles)) ||
       memcmp(equipment.selected_slots,event.context.equipment.selected_slots,sizeof(equipment.selected_slots)) ||
       nr_creation_marker_items(equipment.actor,equipment.handles,items,&creation_epoch)!=NR_APPLIED ||
       creation_epoch!=event.context.creation_epoch || memcmp(items,event.context.items,sizeof(items)))return NR_STALE;
    if(capture(a,&before)!=NR_APPLIED)return NR_STALE;
    index=action.field;
    if(index==7) {
        if(op->kind!=NR_RESOURCE_DELTA || !before.fp_status || !event.observation.fp_status || before.fp!=action.remaining ||
           event.observation.fp!=action.remaining || (int32_t)action.amount_bits<0 || action.amount_bits>(uint32_t)before.fp)return NR_STALE;
    } else {
        const nr_ailment_value *v=&before.values[index],*e=&event.observation.values[index];
        memcpy(&amount,&action.amount_bits,4);
        if(op->kind!=NR_AILMENT_ADD || index==3 || v->status!=7 || e->status!=7 || v->threshold<=0 ||
           v->threshold!=action.threshold || e->threshold!=action.threshold || e->active || e->immune ||
           v->active || v->immune || !isfinite(amount) || amount<=0 || amount>=2147483648.0f)return NR_STALE;
    }
    if(index!=7){
        uint64_t profile=0;unsigned char row[1024];
        if(nr_provider_effect_row(9694230,&profile,row)==NR_APPLIED)return NR_STALE;
    }
    record=&outcomes[(action.sequence-1)%NR_FLASK_CAPACITY][index];
    AcquireSRWLockExclusive(&lock);if(record->claimed){ReleaseSRWLockExclusive(&lock);return NR_UNCERTAIN;}
    record->claimed=1;record->ticket=op->ticket;record->sequence=action.sequence;record->action=action;record->before=before;ReleaseSRWLockExclusive(&lock);
    if(index==7) {
        nr_property_action debit={1,2,(uint32_t)before.fp,action.amount_bits,0,0};result=nr_properties_action(a,&debit,0);
    } else {
        result=flask_apply_buildup(a,&before,index,(int32_t)amount,(accumulate_fn)(base+0x42cd70),action.call_id);
    }
    if(result!=NR_APPLIED)return result;
    if(capture(a,&after)!=NR_APPLIED)return NR_UNCERTAIN;
    if(index==7) {if(!after.fp_status || after.fp!=(int32_t)action.amount_bits)return NR_UNCERTAIN;}
    else {
        int32_t integer=(int32_t)amount;const nr_ailment_value *v=&after.values[index],*b=&before.values[index];uint32_t flags=0;
        if(after.module!=before.module || v->status!=7)return NR_UNCERTAIN;
        if(b->remaining>integer){if(v->remaining!=b->remaining-integer || v->threshold!=b->threshold || v->triggers!=b->triggers)return NR_UNCERTAIN;}
        else {
            int bit=copy(&flags,(void*)(uintptr_t)(after.module+0xb8),4)?(int)((flags>>index)&1u):-1;
            flask_start_watch(a,index,action.call_id,&after,bit);
            /* A submitted cycle can still be waiting for the next engine update. */
            if(!v->active && v->triggers==b->triggers)return NR_UNCERTAIN;
        }
    }
    AcquireSRWLockExclusive(&lock);record->after=after;record->complete=1;current=after;ReleaseSRWLockExclusive(&lock);return NR_APPLIED;
}
int nr_flask_action_receipt(const nr_actor_binding *a,const nr_operation *op,char *out,size_t capacity,uint32_t *size) {
    nr_flask_action action;action_result value;int written;
    if(!enabled || !a || !op || op->payload_size!=sizeof(action))return 0;memcpy(&action,op->payload,sizeof(action));
    if(action.abi!=2 || action.field>7 || !action.sequence || !nr_route_actor_valid(a))return 0;
    AcquireSRWLockShared(&lock);value=outcomes[(action.sequence-1)%NR_FLASK_CAPACITY][action.field];ReleaseSRWLockShared(&lock);
    if(!value.complete || value.ticket!=op->ticket || value.sequence!=action.sequence || memcmp(&value.action,&action,sizeof(action)))return 0;
    if(!out)return 1;
    if(action.field==7)written=sprintf_s(out,capacity,"{\"native_flask\":true,\"call_id\":%llu,\"resource\":\"fp\",\"before\":%d,\"after\":%d}",action.call_id,value.before.fp,value.after.fp);
    else {
        nr_ailment_value *b=&value.before.values[action.field],*v=&value.after.values[action.field];
        float amount;memcpy(&amount,&action.amount_bits,4);
        written=sprintf_s(out,capacity,"{\"native_flask\":true,\"call_id\":%llu,\"ailment_index\":%u,\"native_integer_amount\":%d,\"threshold_before\":%d,\"threshold_after\":%d,\"remaining_before\":%d,\"remaining_after\":%d,\"triggers_before\":%u,\"triggers_after\":%u,\"active_after\":%s}",
            action.call_id,action.field,(int32_t)amount,b->threshold,v->threshold,b->remaining,v->remaining,b->triggers,v->triggers,v->active?"true":"false");
    }
    if(written<=0)return 0;if(size)*size=(uint32_t)written;return 1;
}
