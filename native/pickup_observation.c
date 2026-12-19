#define NR_BUILD
#include "pickup_observation.h"
#include "provider_sources.h"
#include <windows.h>
#include <string.h>
typedef char nr_pickup_record_size[(sizeof(nr_pickup_observation)==384)?1:-1];
typedef char nr_pickup_packet_size[(sizeof(nr_pickup_observation_packet)==1600)?1:-1];
typedef struct pickup_scope {nr_pickup_observation value;uint64_t payload_address;} pickup_scope;
static SRWLOCK lock=SRWLOCK_INIT;static unsigned char *image;
static nr_pickup_observation records[128];static uint64_t sequence,acknowledged,started,source_epoch;static uint32_t enabled,lost;
static __declspec(thread) pickup_scope scopes[16];static __declspec(thread) uint32_t depth;
static __declspec(thread) uint64_t scope_epoch;
static int copy(void *out,uint64_t at,size_t size) {
    if(at<0x10000 || at>=0x800000000000ULL || size>0x800000000000ULL-at)return 0;
    __try {memcpy(out,(void*)(uintptr_t)at,size);return 1;} __except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
void nr_pickup_observation_begin(void *module,int value) {
    nr_provider_sources source;nr_provider_sources_read(&source);
    AcquireSRWLockExclusive(&lock);enabled=(uint32_t)value;
    if(value){image=module;started=source.process_started;source_epoch++;sequence=acknowledged=lost=0;memset(records,0,sizeof(records));}
    ReleaseSRWLockExclusive(&lock);
}
void nr_pickup_observation_enter(const nr_lineage_record *call) {
    pickup_scope scope={0};unsigned char descriptor[0xc0];nr_actor_source actor;uint64_t caller;
    if(!enabled || !call || call->entry.kind!=27)return;
    if(scope_epoch!=source_epoch){depth=0;scope_epoch=source_epoch;}
    if(depth==16){AcquireSRWLockExclusive(&lock);lost=1;ReleaseSRWLockExclusive(&lock);depth=0;return;}
    scope.value.entry=call->entry;scope.value.scope_call_id=call->call_id;scope.value.entered_ms=call->entry.monotonic_ms;scope.value.new_handle=UINT32_MAX;
    nr_provider_actor_read(&actor);scope.value.steam_id=nr_provider_account_now();scope.value.actor=actor.actor;scope.value.actor_epoch=actor.epoch;
    if(copy(descriptor,call->entry.args[1],sizeof(descriptor))) {
        memcpy(&scope.value.descriptor_kind,descriptor+0x58,4);memcpy(&scope.value.uid,descriptor+0x5c,4);memcpy(scope.value.payload,descriptor+8,72);
        if(descriptor[0]==1 && scope.value.uid)scope.value.flags|=1;
    }
    caller=call->entry.stack_readable?call->entry.stack[0]-(uint64_t)(uintptr_t)image:UINT64_MAX;
    scope.value.caller_rva=caller<0x7c5d600?(uint32_t)caller:UINT32_MAX;scope.payload_address=call->entry.args[1]+8;
    scopes[depth++]=scope;
}
void nr_pickup_observation_return(const nr_lineage_record *call) {
    pickup_scope *scope;uint32_t handle;unsigned char payload[72];
    if(!enabled || !call)return;
    if(scope_epoch!=source_epoch){depth=0;scope_epoch=source_epoch;}
    if(!depth)return;
    if(call->state!=NR_CALL_RETURNED){AcquireSRWLockExclusive(&lock);lost=1;ReleaseSRWLockExclusive(&lock);depth=0;return;}
    scope=&scopes[depth-1];
    if(call->entry.kind==28 && call->state==NR_CALL_RETURNED && call->entry.args[2]==scope->payload_address && copy(&handle,call->entry.args[1],4)) {
        scope->value.factory_call_id=call->call_id;scope->value.new_handle=handle;scope->value.flags|=2;
        if(copy(payload,scope->payload_address,72) && !memcmp(payload,scope->value.payload,72))scope->value.flags|=16;
    }
    if(call->entry.kind==27 && call->call_id==scope->value.scope_call_id) {
        nr_pickup_observation value=scope->value;nr_actor_source actor;nr_marker_item items[6];uint64_t epoch;
        uint32_t handles[6]={UINT32_MAX,UINT32_MAX,UINT32_MAX,UINT32_MAX,UINT32_MAX,UINT32_MAX};
        depth--;if(!(value.flags&1))return;value.returned_ms=call->return_ms;
        nr_provider_actor_read(&actor);
        if(actor.status && actor.actor==value.actor && actor.epoch==value.actor_epoch && value.steam_id && nr_provider_account_now()==value.steam_id)value.flags|=8;
        if(call->state==NR_CALL_RETURNED && (value.flags&27)==27 && value.new_handle!=UINT32_MAX) {
            handles[0]=value.new_handle;
            if(nr_creation_marker_items(value.actor,handles,items,&epoch)==NR_APPLIED && items[0].definition){value.inventory_item=items[0];value.flags|=4;}
        }
        value.reason=call->state!=NR_CALL_RETURNED?1:(value.flags&31)!=31?2:0;
        AcquireSRWLockExclusive(&lock);if(sequence-acknowledged>=128)lost=1;value.sequence=++sequence;records[(sequence-1)%128]=value;ReleaseSRWLockExclusive(&lock);
    }
}
NR_API int nr_pickup_observations_read(uint64_t after,nr_pickup_observation_packet *out) {
    uint64_t first,i;if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));
    AcquireSRWLockShared(&lock);out->abi=1;out->enabled=enabled;out->lost=lost;out->record_bytes=sizeof(nr_pickup_observation);
    out->process_started=started;out->source_epoch=source_epoch;out->read_ms=GetTickCount64();out->last_sequence=sequence;
    first=acknowledged+1;if(sequence>=128 && first<sequence-127)first=sequence-127;out->first_sequence=first;
    if(after!=UINT64_MAX){if(after>=first)first=after+1;for(i=first;i<=sequence && out->count<4;i++)out->records[out->count++]=records[(i-1)%128];}
    ReleaseSRWLockShared(&lock);return NR_APPLIED;
}
NR_API int nr_pickup_observations_acknowledge(const nr_pickup_ack *q) {
    int result=NR_STALE;if(!q)return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&lock);
    if(enabled && !lost && q->process_started==started && q->source_epoch==source_epoch &&
       q->expected_ack==acknowledged && q->consumed>=acknowledged && q->consumed<=sequence){acknowledged=q->consumed;result=NR_APPLIED;}
    ReleaseSRWLockExclusive(&lock);return result;
}
