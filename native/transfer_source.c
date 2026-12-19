#define NR_BUILD
#include "transfer_source.h"
#include "inventory_observation.h"
#include "transfer_identity.inc"
#include "binding_rotation.h"
#include "production_host.h"
#include "scheduler.h"
#include <windows.h>
#include <string.h>
typedef struct transfer_scope {
    uint64_t call_id,serialize_call,serialize_epoch;nr_marker_item before_serialize;uint32_t kind,uid;uint64_t incoming_payload;
    /* Scoped to the native drop/swap call. The inventory can already be
     * missing the outgoing item by the nested serialize callback. */
    uint64_t before_epoch;
    nr_marker_item before[6];
    unsigned char incoming[0x48];
    nr_marker_item outgoing;unsigned char payload[0x48];uint32_t outgoing_valid;
} transfer_scope;
typedef struct transfer_link {
    nr_transfer_event event;uint32_t used,drop_emitted,pickup_emitted,new_handle;uint64_t pickup_call,pickup_ms;
} transfer_link;
static SRWLOCK lock=SRWLOCK_INIT;static nr_actor_binding owner;static int enabled,ready,lost;
static uint64_t started,source_epoch,account,sequence,acknowledged,creation_epoch;
static transfer_link links[NR_TRANSFER_CAPACITY];static nr_transfer_event events[NR_TRANSFER_CAPACITY];
static __declspec(thread) transfer_scope scopes[16];static __declspec(thread) uint32_t depth;
static int copy(void *out,uint64_t at,size_t size) {
    if(at<0x10000 || at>=0x800000000000ULL || size>0x800000000000ULL-at)return 0;
    __try {memcpy(out,(void*)(uintptr_t)at,size);return 1;} __except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
static void fail(void){AcquireSRWLockExclusive(&lock);lost=1;ready=0;ReleaseSRWLockExclusive(&lock);}
void nr_transfer_begin(void *module,int value) {
    nr_provider_sources source;(void)module;nr_provider_sources_read(&source);
    AcquireSRWLockExclusive(&lock);enabled=value;ready=0;started=source.process_started;
    if(value){source_epoch++;sequence=acknowledged=creation_epoch=account=0;lost=0;memset(&owner,0,sizeof(owner));memset(links,0,sizeof(links));memset(events,0,sizeof(events));}
    ReleaseSRWLockExclusive(&lock);
}
void nr_transfer_set_ready(int value){AcquireSRWLockExclusive(&lock);ready=enabled && value && !lost;ReleaseSRWLockExclusive(&lock);}
void nr_transfer_new_run(void) {
    AcquireSRWLockExclusive(&lock);memset(&owner,0,sizeof(owner));source_epoch++;
    ready=lost=0;sequence=acknowledged=creation_epoch=0;memset(events,0,sizeof(events));
    memset(links,0,sizeof(links));
    ReleaseSRWLockExclusive(&lock);
}
int nr_transfer_rotate_binding(const nr_actor_binding *before,const nr_actor_binding *after,int commit) {
    uint32_t i;int result=NR_APPLIED;if(!enabled)return result;
    AcquireSRWLockExclusive(&lock);
    if(!owner.key && !lost && !sequence){ReleaseSRWLockExclusive(&lock);return NR_APPLIED;}
    if(owner.key!=before->key || owner.epoch!=before->epoch || sequence!=acknowledged || depth)result=NR_STALE;
    for(i=0;!lost && result==NR_APPLIED && i<NR_TRANSFER_CAPACITY;i++)if(links[i].used && !links[i].drop_emitted)result=NR_STALE;
    if(result==NR_APPLIED && commit) {
        owner=*after;source_epoch++;sequence=acknowledged=creation_epoch=0;ready=0;
        memset(events,0,sizeof(events));
        /* A completed drop can remain on the ground across a same-run revival.
         * The pickup is emitted under the new actor; its original UID and
         * synchronous drop call still identify the archived weapon. */
        for(i=0;i<NR_TRANSFER_CAPACITY;i++){
            if(lost || links[i].pickup_emitted)memset(&links[i],0,sizeof(links[i]));
        }
        lost=0;
    }
    ReleaseSRWLockExclusive(&lock);return result;
}
int nr_transfer_bind(const nr_actor_binding *actor,uint64_t process,uint64_t steam) {
    if(!enabled)return NR_APPLIED;
    if(!actor || !nr_route_actor_valid(actor))return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&lock);
    if(owner.key && (owner.key!=actor->key || owner.epoch!=actor->epoch || started!=process || account!=steam)){lost=1;ready=0;}
    else {
        /* A failed first observation has no published receipt to recover.
         * Re-arm at a verified binding outside all item calls. */
        if(lost && owner.key && !depth && !sequence && !acknowledged &&
           actor->actor==owner.actor && GetCurrentThreadId()==owner.game_thread_id) {
            memset(links,0,sizeof(links));creation_epoch=0;source_epoch++;lost=0;
        }
        owner=*actor;started=process;account=steam;ready=!lost;
    }
    ReleaseSRWLockExclusive(&lock);return lost?NR_STALE:NR_APPLIED;
}
/* Only report changes, outside callbacks and outside the transfer lock. */
void nr_production_log_wait(const char *step,int result);static volatile LONG trace[17];
void nr_transfer_placement_stat(int result) {
    if(result>=1 && result<=5)InterlockedIncrement(&trace[11+result]);
}
void nr_ground_flush(void);
static void transfer_trace(void) {
    static uint64_t next;
    static const char *names[]={"drop_enter","drop_scope_unavailable","drop_serialize","drop_recent_match","drop_missing_identity","drop_descriptor","drop_uid_link","drop_confirmed","pickup_uid_match","pickup_confirmed","drop_entry_match","drop_untracked_item",
        "placement_ordinary","placement_growth","placement_transfer_preserved","inventory_ordinary","inventory_growth"};
    uint64_t now=GetTickCount64();
    if(now<next)return;
    next=now+500;
    nr_ground_flush();
    for(unsigned i=0;i<sizeof(trace)/sizeof(trace[0]);i++){
        LONG count=InterlockedExchange(&trace[i],0);
        if(count)nr_production_log_wait(names[i],(int)count);
    }
}
static int live(void) {
    nr_actor_source actor;int value;AcquireSRWLockShared(&lock);value=ready;ReleaseSRWLockShared(&lock);
    if(!value || GetCurrentThreadId()!=owner.game_thread_id || !nr_route_actor_valid(&owner) || nr_provider_account_now()!=account)return 0;
    nr_provider_actor_read(&actor);return actor.status && actor.epoch==owner.epoch && actor.actor==(uint64_t)(uintptr_t)owner.actor;
}
static void bind_descriptor(const nr_lineage_record *call,uint64_t descriptor) {
    transfer_scope *scope;unsigned char raw[0xc0];uint32_t uid,i,free_index=UINT32_MAX;
    if(!depth || !live() || !copy(raw,descriptor,sizeof(raw)))return;scope=&scopes[depth-1];
    memcpy(&uid,raw+0x5c,4);
    if(raw[0]==1 && uid)InterlockedIncrement(&trace[5]);
    /* Match the serialized weapon and its actual UID, not the loot flags. */
    if(!scope->outgoing_valid || raw[0]!=1 || !uid || uid==scope->uid || memcmp(raw+8,scope->payload,0x48))return;
    AcquireSRWLockExclusive(&lock);
    for(i=0;i<NR_TRANSFER_CAPACITY;i++) {
        if(!links[i].used || links[i].pickup_emitted){if(free_index==UINT32_MAX)free_index=i;}
        if(links[i].used && !links[i].pickup_emitted && links[i].event.uid==uid) {
            if(links[i].event.old_item.creation_id==scope->outgoing.creation_id && !memcmp(links[i].event.payload,scope->payload,0x48)){scope->outgoing_valid=0;goto done;}
            lost=1;ready=0;goto done;
        }
    }
    if(free_index==UINT32_MAX){lost=1;ready=0;goto done;}
    {transfer_link *link=&links[free_index];memset(link,0,sizeof(*link));link->used=1;
     link->event.call_id=call->call_id;link->event.scope_id=scope->call_id;link->event.occurred_ms=call->entry.monotonic_ms;
     link->event.actor_key=owner.key;link->event.actor_epoch=owner.epoch;link->event.steam_id=account;link->event.creation_epoch=creation_epoch;
     InterlockedIncrement(&trace[6]);link->event.uid=uid;link->event.old_handle=scope->outgoing.handle;link->event.new_handle=UINT32_MAX;link->event.old_item=scope->outgoing;
     memcpy(link->event.payload,scope->payload,0x48);scope->outgoing_valid=0;}
done:ReleaseSRWLockExclusive(&lock);
}
void nr_transfer_enter(const nr_lineage_record *call) {
    uint32_t kind;if(!enabled || !call)return;kind=call->entry.kind;if(kind<23)return;
    if(kind==23 || kind==27) {
        transfer_scope value={0};unsigned char descriptor[0xc0];
        if(kind==23)InterlockedIncrement(&trace[0]);
        if(!live()){if(kind==23)InterlockedIncrement(&trace[1]);return;}if(depth==16){fail();return;}
        value.call_id=call->call_id;value.kind=kind;
        if(kind==27 && copy(descriptor,call->entry.args[1],sizeof(descriptor))) {
            if(descriptor[0]==1){memcpy(&value.uid,descriptor+0x5c,4);value.incoming_payload=call->entry.args[1]+8;memcpy(value.incoming,descriptor+8,0x48);}
        }
        if(kind==23 || value.uid) {
            nr_equipment_source gear;
            if(nr_provider_equipment_at_event(&gear)==NR_APPLIED && gear.actor==(uint64_t)(uintptr_t)owner.actor &&
               gear.actor_epoch==owner.epoch) {
                /* Individual entries are zero-initialized and populated only
                 * after verification. Another slot may be unreadable. */
                (void)nr_creation_marker_items(gear.actor,gear.handles,value.before,&value.before_epoch);
            }
        }
        scopes[depth++]=value;
    } else if(kind==24 && depth && (scopes[depth-1].kind==23 || scopes[depth-1].uid) && live()) {
        transfer_scope *scope=&scopes[depth-1];uint32_t handles[6];nr_marker_item values[6];uint64_t epoch;
        /* A pickup can serialize the equipped weapon it displaces. Pair only
         * the latest serialization with its matching outgoing descriptor. */
        if(scope->kind==27)scope->outgoing_valid=0;
        memset(handles,0xff,sizeof(handles));scope->serialize_call=0;
        InterlockedIncrement(&trace[2]);
        if(copy(handles,call->entry.args[1],4)) {
            uint32_t j;int confirmed,untracked=0;
            (void)nr_creation_marker_items((uint64_t)(uintptr_t)owner.actor,handles,values,&epoch);
            confirmed=values[0].creation_id && values[0].domain_key && values[0].domain_revision;
            if(!confirmed) {
                for(j=0;j<6;j++) {
                    const nr_marker_item *old=&scope->before[j];
                    if(old->handle!=handles[0] || !old->definition)continue;
                    if(!old->domain_key && !old->domain_revision &&
                       (old->attachments[0]<9801000 || old->attachments[0]>=9802000))untracked=1;
                    if(scope->before_epoch==epoch && old->creation_id && old->domain_key && old->domain_revision &&
                       transfer_compatible(old,values)) {
                        values[0]=*old;confirmed=1;InterlockedIncrement(&trace[10]);
                    }
                    break;
                }
            }
            if(!confirmed && !untracked) {
                nr_marker_item recent;uint64_t recent_epoch;
                if(nr_inventory_recent_item((uint64_t)(uintptr_t)owner.actor,owner.epoch,account,handles[0],&recent,&recent_epoch) &&
                   recent_epoch==epoch && transfer_compatible(&recent,values)){
                    values[0]=recent;confirmed=1;InterlockedIncrement(&trace[3]);
                }
            }
            if(confirmed){
                scope->before_serialize=values[0];scope->serialize_epoch=epoch;scope->serialize_call=call->call_id;
            }else if(untracked)InterlockedIncrement(&trace[11]);
            else InterlockedIncrement(&trace[4]);
        }
    } else if(kind==25 || kind==26)bind_descriptor(call,call->entry.args[1]);
}
void nr_transfer_return(const nr_lineage_record *call) {
    uint32_t kind,i,handle;transfer_scope *scope;
    if(!enabled || !call)return;kind=call->entry.kind;if(kind<23)return;
    if(call->state!=NR_CALL_RETURNED){nr_transfer_abandon();return;}
    if(kind==23 || kind==27) {
        if(depth && scopes[depth-1].call_id==call->call_id){depth--;return;}
        if(depth){depth=0;fail();}return;
    }
    if(!depth || !live() || call->state!=NR_CALL_RETURNED)return;scope=&scopes[depth-1];
    if(kind==24 && (scope->kind==23 || scope->uid) && copy(&handle,call->entry.args[1],4)) {
        uint32_t handles[6]={UINT32_MAX,UINT32_MAX,UINT32_MAX,UINT32_MAX,UINT32_MAX,UINT32_MAX};nr_marker_item values[6];uint64_t epoch;
        if(scope->outgoing_valid){fail();return;}
        handles[0]=handle;
        if(scope->serialize_call==call->call_id && scope->before_serialize.handle==handle) {
            values[0]=scope->before_serialize;epoch=scope->serialize_epoch;
        } else if(scope->kind==27 || nr_creation_marker_items((uint64_t)(uintptr_t)owner.actor,handles,values,&epoch)!=NR_APPLIED ||
                  !values[0].creation_id || !values[0].domain_key || !values[0].domain_revision)return;
        if(!copy(scope->payload,call->entry.args[0],0x48))return;
        scope->outgoing=values[0];scope->outgoing_valid=1;creation_epoch=epoch;
    } else if(kind==28 && scope->kind==27 && scope->uid && call->entry.args[2]==scope->incoming_payload && copy(&handle,call->entry.args[1],4) && handle!=UINT32_MAX) {
        AcquireSRWLockExclusive(&lock);
        for(i=0;i<NR_TRANSFER_CAPACITY;i++)if(links[i].used && !links[i].pickup_emitted && links[i].event.uid==scope->uid) {
            if(memcmp(scope->incoming,links[i].event.payload,0x48))break;
            if(links[i].pickup_call && links[i].new_handle!=handle){lost=1;ready=0;break;}
            InterlockedIncrement(&trace[8]);links[i].new_handle=handle;links[i].pickup_call=call->call_id;links[i].pickup_ms=call->return_ms;break;
        }
        ReleaseSRWLockExclusive(&lock);
    }
}
void nr_transfer_abandon(void){if(depth){depth=0;fail();}}
int nr_transfer_pending_handle(uint32_t handle) {
    uint32_t i;int found=0;AcquireSRWLockShared(&lock);
    if(enabled && !lost)for(i=0;i<NR_TRANSFER_CAPACITY;i++)if(links[i].used && !links[i].pickup_emitted && links[i].pickup_call && links[i].new_handle==handle){found=1;break;}
    ReleaseSRWLockShared(&lock);return found;
}
int nr_transfer_holds_creation(uint64_t id) {
    uint32_t i;int found=0;AcquireSRWLockShared(&lock);
    if(enabled)for(i=0;i<NR_TRANSFER_CAPACITY;i++)if(links[i].used && !links[i].pickup_emitted && links[i].event.old_item.creation_id==id){found=1;break;}
    ReleaseSRWLockShared(&lock);
    if(enabled && !found)for(i=0;i<depth;i++)if((scopes[i].outgoing_valid && scopes[i].outgoing.creation_id==id) ||
        (scopes[i].serialize_call && scopes[i].before_serialize.creation_id==id)){found=1;break;}
    return found;
}
static int emit(transfer_link *link,uint32_t kind) {
    nr_transfer_event value=link->event;
    if(sequence-acknowledged==NR_TRANSFER_CAPACITY){lost=1;ready=0;return 0;}
    value.kind=kind;value.sequence=++sequence;
    if(kind==2){value.actor_key=owner.key;value.actor_epoch=owner.epoch;value.call_id=link->pickup_call;value.occurred_ms=link->pickup_ms;value.new_handle=link->new_handle;}
    InterlockedIncrement(&trace[kind==1?7:9]);
    events[(sequence-1)%NR_TRANSFER_CAPACITY]=value;return 1;
}
NR_API void nr_transfer_phase(void) {
    uint32_t i;
    if(!enabled || !nr_scheduler_on_observed_phase())return;
    transfer_trace();if(!live())return;
    for(i=0;i<NR_TRANSFER_CAPACITY;i++) {
        transfer_link *link=&links[i];nr_marker_item new_item;uint64_t epoch;int result;
        if(!link->used || link->pickup_emitted)continue;
        if(!link->drop_emitted && nr_creation_transfer_absent(&link->event.old_item)==NR_APPLIED) {
            AcquireSRWLockExclusive(&lock);link->drop_emitted=(uint32_t)emit(link,1);ReleaseSRWLockExclusive(&lock);
        }
        if(!link->drop_emitted || !link->pickup_call)continue;
        result=nr_creation_transfer_admit(&link->event.old_item,link->new_handle,link->pickup_ms,&new_item,&epoch);
        if(result!=NR_APPLIED)continue;
        AcquireSRWLockExclusive(&lock);link->event.new_item=new_item;link->event.creation_epoch=epoch;link->pickup_emitted=(uint32_t)emit(link,2);ReleaseSRWLockExclusive(&lock);
    }
}
NR_API int nr_transfer_read(uint64_t after,nr_transfer_packet *out) {
    uint64_t i;if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;out->read_ms=GetTickCount64();
    AcquireSRWLockShared(&lock);out->enabled=(uint32_t)enabled;out->ready=(uint32_t)ready;out->lost=(uint32_t)lost;
    out->process_started=started;out->source_epoch=source_epoch;out->actor_key=owner.key;out->actor_epoch=owner.epoch;out->steam_id=account;
    out->first_sequence=acknowledged+1;out->last_sequence=sequence;out->acknowledged=acknowledged;
    if(after!=UINT64_MAX)for(i=after>acknowledged?after+1:acknowledged+1;i<=sequence && out->count<4;i++)out->records[out->count++]=events[(i-1)%NR_TRANSFER_CAPACITY];
    ReleaseSRWLockShared(&lock);return NR_APPLIED;
}
NR_API int nr_transfer_acknowledge(const nr_transfer_ack *q) {
    int result=NR_STALE;if(!q)return NR_UNSUPPORTED;AcquireSRWLockExclusive(&lock);
    if(q->process_started==started && q->source_epoch==source_epoch && q->actor_epoch==owner.epoch && q->expected_ack==acknowledged && q->consumed>=acknowledged && q->consumed<=sequence){acknowledged=q->consumed;result=NR_APPLIED;}
    ReleaseSRWLockExclusive(&lock);return result;
}
