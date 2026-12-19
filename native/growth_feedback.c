#define NR_BUILD
#include "growth_feedback.h"
#include "kill_marker.h"
#include "production_host.h"
#include "provider_sources.h"
#include "scheduler.h"
#include <windows.h>
#include <string.h>
#include <math.h>

#define FEEDBACK_HISTORY 4096
typedef struct witness {nr_operation op;nr_actor_binding actor;uint64_t observed_ms;uint32_t before[5],after[5];int valid,verified,changed;} witness;
typedef struct delivery {nr_feedback_request request;nr_feedback_receipt receipt;nr_actor_binding actor;} delivery;
static SRWLOCK feedback_lock=SRWLOCK_INIT;
static nr_feedback_profile policy;static int enabled;static uint32_t used;static uint64_t pulse_actor,pulse_epoch;
static witness evidence[NR_QUEUE];static delivery deliveries[FEEDBACK_HISTORY];
static const uint32_t offsets[5]={56,60,64,68,476};
static uint32_t word(const unsigned char *at){uint32_t v;memcpy(&v,at,4);return v;}
NR_API int nr_feedback_begin(void *module,const nr_feedback_profile *p) {
    uint32_t i;float duration;(void)module;
    if(enabled || !p || p->magic!=NR_FEEDBACK_MAGIC || p->abi!=1 || p->image_size!=0x7c5d600 || p->pe_timestamp!=0x69e0dc2a ||
       p->pulse<=0 || p->source!=16 || p->reserved[0] || p->reserved[1] || p->reserved[2])return NR_UNSUPPORTED;
    for(i=0;i<3;i++)if(p->physical[i]<=0 || p->pulse==p->physical[i])return NR_UNSUPPORTED;
    {const uint32_t rates[]={16,20,24,56,60,64,68,476};for(i=0;i<8;i++)if(word(p->row+rates[i])!=0x3f800000)return NR_UNSUPPORTED;}
    {const uint32_t chains[]={260,292,296,300,780};for(i=0;i<5;i++)if((int32_t)word(p->row+chains[i])!=-1)return NR_UNSUPPORTED;}
    memcpy(&duration,p->row+8,4);if(!isfinite(duration) || duration<=0 || duration>0.1f || word(p->row+368)!=350300)return NR_UNSUPPORTED;
    policy=*p;enabled=1;return NR_PENDING;
}
void nr_feedback_before(const nr_operation *op,const nr_actor_binding *actor,int previous_slot,int32_t id,const nr_scalar_field *fields,uint32_t count) {
    witness next={0};uint32_t i,j,mask=0;int matched=0;
    if(!enabled || !op || !actor || op->kind!=NR_EFFECT_UPSERT || strcmp(op->source_key,"positive:3") || count!=5 || !nr_admitted_thread() || !op->ticket)return;
    for(i=0;i<3;i++)if(id==policy.physical[i])matched=1;if(!matched)return;
    for(i=0;i<5;i++) {
        float v;if(fields[i].format!=NR_F32)return;memcpy(&v,&fields[i].bits,4);if(!isfinite(v) || v<1)return;
        for(j=0;j<5;j++)if(fields[i].offset==offsets[j])break;
        if(j==5 || (mask&(1U<<j)))return;mask|=1U<<j;next.after[j]=fields[i].bits;
    }
    if(previous_slot>=0) {if(nr_isolated_attack_consumption(actor,(uint32_t)previous_slot,next.before)!=NR_APPLIED)return;}
    else {
        /* This is a pending neutral witness. Successful isolated_upsert below
         * must still prove no existing template/node before first creation;
         * only its final verified NR_APPLIED receipt makes this eligible. */
        if(!nr_route_actor_valid(actor))return;for(i=0;i<5;i++)next.before[i]=0x3f800000;
    }
    next.op=*op;next.actor=*actor;next.observed_ms=GetTickCount64();next.valid=1;
    AcquireSRWLockExclusive(&feedback_lock);evidence[op->ticket%NR_QUEUE]=next;ReleaseSRWLockExclusive(&feedback_lock);
}
void nr_feedback_verified(const nr_operation *op,const nr_actor_binding *actor,uint32_t slot) {
    uint32_t bits[5];witness *w;
    if(!enabled || !op || !actor || nr_isolated_attack_consumption(actor,slot,bits)!=NR_APPLIED)return;
    AcquireSRWLockExclusive(&feedback_lock);w=&evidence[op->ticket%NR_QUEUE];
    if(w->valid && w->op.ticket==op->ticket && w->actor.key==actor->key && w->actor.epoch==actor->epoch && !memcmp(w->after,bits,sizeof(bits))) {
        uint32_t i;int increase=0,nondecreasing=1;
        for(i=0;i<5;i++){float prior,after;memcpy(&prior,&w->before[i],4);memcpy(&after,&bits[i],4);if(after<prior)nondecreasing=0;if(after>prior)increase=1;}
        w->verified=1;w->changed=nondecreasing && increase;
    }
    ReleaseSRWLockExclusive(&feedback_lock);
}
static int eligible(const nr_feedback_request *r,witness *out,uint32_t *reason) {
    nr_operation actual;nr_receipt receipt;nr_marker_event marker;nr_production_claim scope;witness w;
    *reason=0;if(!enabled)return NR_UNSUPPORTED;
    AcquireSRWLockShared(&feedback_lock);w=evidence[r->ticket%NR_QUEUE];ReleaseSRWLockShared(&feedback_lock);
    if(!w.valid || !w.verified){*reason=1;return NR_STALE;}
    if(!w.changed){*reason=2;return NR_STALE;}
    if(w.op.ticket!=r->ticket || w.op.source_revision!=r->source_revision || w.actor.key!=r->actor_key ||
       w.actor.epoch!=r->actor_epoch || GetTickCount64()-w.observed_ms>2500){*reason=3;return NR_STALE;}
    if(nr_applied_operation(r->ticket,&actual,&receipt)!=NR_APPLIED || actual.source_revision!=r->source_revision ||
       actual.actor_key!=r->actor_key || actual.actor_epoch!=r->actor_epoch || actual.kind!=NR_EFFECT_UPSERT){*reason=4;return NR_STALE;}
    if(nr_marker_witness(r->process_started,r->actor_epoch,r->sequence,r->call_id,&marker)!=NR_APPLIED ||
       marker.actor_key!=r->actor_key || marker.steam_id!=r->steam_id || marker.returned_ms>w.observed_ms ||
       w.observed_ms-marker.returned_ms>2500){*reason=5;return NR_STALE;}
    scope.process_started=r->process_started;scope.actor_key=r->actor_key;scope.actor_epoch=r->actor_epoch;scope.steam_id=r->steam_id;
    if(nr_production_scope_ready(&scope)!=NR_APPLIED){*reason=6;return NR_STALE;}
    *out=w;return NR_APPLIED;
}
NR_API int nr_feedback_request_once(const nr_feedback_request *r,nr_feedback_receipt *out) {
    uint32_t i;witness w;int status;
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;out->status=NR_UNSUPPORTED;
    if(!r || r->abi!=1 || r->reserved || !r->call_id || !r->ticket || !r->sequence || !r->source_revision || !enabled)return NR_UNSUPPORTED;
    AcquireSRWLockShared(&feedback_lock);
    for(i=0;i<used;i++)if(deliveries[i].request.process_started==r->process_started && deliveries[i].request.actor_epoch==r->actor_epoch && deliveries[i].request.call_id==r->call_id) {
        *out=deliveries[i].receipt;status=memcmp(&deliveries[i].request,r,sizeof(*r))?NR_STALE:out->status==NR_APPLIED?NR_ALREADY_APPLIED:(int)out->status;
        ReleaseSRWLockShared(&feedback_lock);out->status=(uint32_t)status;return status;
    }
    ReleaseSRWLockShared(&feedback_lock);
    status=eligible(r,&w,&out->reason);if(status!=NR_APPLIED){out->status=(uint32_t)status;return status;}
    AcquireSRWLockExclusive(&feedback_lock);
    for(i=0;i<used;i++)if(deliveries[i].request.process_started==r->process_started && deliveries[i].request.actor_epoch==r->actor_epoch && deliveries[i].request.call_id==r->call_id) {
        *out=deliveries[i].receipt;status=memcmp(&deliveries[i].request,r,sizeof(*r))?NR_STALE:out->status==NR_APPLIED?NR_ALREADY_APPLIED:(int)out->status;
        ReleaseSRWLockExclusive(&feedback_lock);out->status=(uint32_t)status;return status;
    }
    if(used==FEEDBACK_HISTORY){ReleaseSRWLockExclusive(&feedback_lock);out->status=NR_FULL;return NR_FULL;}
    deliveries[used].request=*r;deliveries[used].actor=w.actor;
    deliveries[used].receipt.abi=1;deliveries[used].receipt.call_id=r->call_id;deliveries[used].receipt.ticket=r->ticket;
    deliveries[used].receipt.queued_ms=GetTickCount64();*out=deliveries[used++].receipt;
    ReleaseSRWLockExclusive(&feedback_lock);return NR_PENDING;
}
NR_API int nr_feedback_read(uint64_t call,nr_feedback_receipt *out) {
    uint32_t i;if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;out->status=NR_UNSUPPORTED;
    AcquireSRWLockShared(&feedback_lock);for(i=0;i<used;i++)if(deliveries[i].receipt.call_id==call){*out=deliveries[i].receipt;break;}
    ReleaseSRWLockShared(&feedback_lock);return (int)out->status;
}
NR_API void nr_feedback_phase(void) {
    uint32_t i,limit;if(!enabled || !nr_scheduler_on_observed_phase() || !nr_admitted_thread())return;
    AcquireSRWLockShared(&feedback_lock);limit=used;ReleaseSRWLockShared(&feedback_lock);
    for(i=0;i<limit;i++) {
        delivery next;witness w;int status;uint64_t address;unsigned char row[1024];uint32_t reason=0;
        AcquireSRWLockExclusive(&feedback_lock);next=deliveries[i];
        if(next.receipt.status!=NR_PENDING){ReleaseSRWLockExclusive(&feedback_lock);continue;}
        /* Mark before any engine invocation. An uncertain call never retries. */
        deliveries[i].receipt.status=NR_UNCERTAIN;ReleaseSRWLockExclusive(&feedback_lock);
        status=eligible(&next.request,&w,&reason);
        if(status==NR_APPLIED && (nr_provider_effect_row(policy.pulse,&address,row)!=NR_APPLIED || memcmp(row,policy.row,1024)))status=NR_UNSUPPORTED;
        if(status==NR_APPLIED && !pulse_actor && nr_route_template_absent(&w.actor,policy.pulse)!=NR_APPLIED)status=NR_STALE;
        if(status==NR_APPLIED && pulse_actor && (pulse_actor!=w.actor.key || pulse_epoch!=w.actor.epoch))status=NR_STALE;
        if(status==NR_APPLIED){pulse_actor=w.actor.key;pulse_epoch=w.actor.epoch;status=nr_route_pulse(&w.actor,policy.pulse,policy.source);}
        AcquireSRWLockExclusive(&feedback_lock);deliveries[i].receipt.status=(uint32_t)status;deliveries[i].receipt.reason=reason;deliveries[i].receipt.finished_ms=GetTickCount64();ReleaseSRWLockExclusive(&feedback_lock);
    }
}
