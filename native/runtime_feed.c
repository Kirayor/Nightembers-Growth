#define NR_BUILD
#include "runtime_feed.h"
#include <windows.h>
#include <string.h>
static SRWLOCK feed_lock=SRWLOCK_INIT;
static nr_runtime_event events[256];
static char snapshot[NR_FEED_SNAPSHOT];
static uint32_t snapshot_size,feed_origin,feed_state;
static uint64_t epoch,sequence,first=1,snapshot_at;
static volatile LONG stop_requested;
static int admitted(uint32_t proofs){return proofs==NR_REQUIRED_PROOFS && nr_admitted_thread();}
static int json_object(const char *json,uint32_t size,uint32_t capacity) {
    return json && size>=2 && size<=capacity && json[0]=='{' && json[size-1]=='}' && !memchr(json,0,size);
}
NR_API int nr_runtime_start(uint32_t origin,uint32_t proofs) {
    if((origin!=1 && origin!=2) || !admitted(proofs))return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&feed_lock);
    if(feed_state==1 || feed_state==2){ReleaseSRWLockExclusive(&feed_lock);return NR_STALE;}
    feed_origin=origin;feed_state=1;epoch++;first=sequence+1;snapshot_size=0;snapshot_at=0;InterlockedExchange(&stop_requested,0);
    ReleaseSRWLockExclusive(&feed_lock);return NR_APPLIED;
}
NR_API int nr_runtime_snapshot(const char *json,uint32_t size,uint32_t proofs) {
    if(!admitted(proofs) || !json_object(json,size,NR_FEED_SNAPSHOT))return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&feed_lock);
    if(feed_state!=1){ReleaseSRWLockExclusive(&feed_lock);return NR_STALE;}
    memcpy(snapshot,json,size);snapshot_size=size;snapshot_at=GetTickCount64();
    ReleaseSRWLockExclusive(&feed_lock);return NR_APPLIED;
}
NR_API int nr_runtime_event_publish(const char *json,uint32_t size,uint32_t proofs) {
    nr_runtime_event *event;
    if(!admitted(proofs) || !json_object(json,size,NR_FEED_EVENT))return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&feed_lock);
    if(feed_state!=1 || !snapshot_size){ReleaseSRWLockExclusive(&feed_lock);return NR_STALE;}
    event=&events[sequence++%256];event->sequence=sequence;event->size=size;event->reserved=0;memcpy(event->json,json,size);
    ReleaseSRWLockExclusive(&feed_lock);return NR_APPLIED;
}
NR_API int nr_runtime_read(uint64_t after,nr_runtime_packet *out) {
    uint64_t begin,i;uint32_t proofs=nr_capabilities();
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));
    AcquireSRWLockShared(&feed_lock);
    out->abi=1;out->origin=feed_origin;out->state=feed_state;out->proofs=proofs;out->epoch=epoch;
    begin=sequence>=first+256?sequence-255:first;
    out->first_sequence=begin;out->last_sequence=sequence;out->overwritten=begin-first;
    out->uptime_ms=GetTickCount64();out->snapshot_at_ms=snapshot_at;out->snapshot_size=snapshot_size;
    if(snapshot_size)memcpy(out->snapshot,snapshot,snapshot_size);
    if(after>=begin){if(after==UINT64_MAX){ReleaseSRWLockShared(&feed_lock);return NR_APPLIED;}begin=after+1;}
    for(i=begin;i<=sequence && out->count<NR_FEED_PAGE;i++)out->events[out->count++]=events[(i-1)%256];
    ReleaseSRWLockShared(&feed_lock);return NR_APPLIED;
}
NR_API int nr_runtime_request_stop(void) {
    AcquireSRWLockExclusive(&feed_lock);
    if(feed_state!=1 && feed_state!=2){int result=feed_state==3?NR_APPLIED:NR_UNSUPPORTED;ReleaseSRWLockExclusive(&feed_lock);return result;}
    feed_state=2;InterlockedExchange(&stop_requested,1);ReleaseSRWLockExclusive(&feed_lock);return NR_PENDING;
}
NR_API int nr_runtime_on_phase(void) {
    int result;if(!InterlockedCompareExchange(&stop_requested,0,0))return NR_PENDING;
    result=nr_shutdown_on_phase();if(result==NR_UNSUPPORTED)return result;
    AcquireSRWLockExclusive(&feed_lock);
    feed_state=result==NR_APPLIED?3:4;InterlockedExchange(&stop_requested,0);ReleaseSRWLockExclusive(&feed_lock);return result;
}
