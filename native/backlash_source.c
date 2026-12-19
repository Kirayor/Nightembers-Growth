#define NR_BUILD
#include "backlash_source.h"
#include "kill_marker.h"
#include "provider_sources.h"
#include "production_host.h"
#include "scheduler.h"
#include "backlash_route.inc"
#include "source_witness.h"
#include <windows.h>
#include <string.h>
#include <math.h>
static SRWLOCK lock=SRWLOCK_INIT;
static nr_backlash_profile policy;static nr_actor_binding owner;static nr_backlash_status published;
static unsigned char *image;static int enabled;static uint32_t installed,owned_scope,eligible;
static uint64_t started,steam,source_epoch=1,revision,last_call,group_generation[3];
static struct {uint64_t node,call,expiry;float last_remaining;} markers[5];
static const uint32_t group_of[5]={0,1,1,2,2};
static int copy(void *out,uint64_t at,size_t n) {
    if(at<0x10000 || at>=0x800000000000ULL || n>0x800000000000ULL-at)return 0;
    __try{memcpy(out,(void*)(uintptr_t)at,n);return 1;}__except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
static uint32_t word(const void *p){uint32_t v;memcpy(&v,p,4);return v;}
static uint16_t half(const void *p){uint16_t v;memcpy(&v,p,2);return v;}
#include <stddef.h>
#include <stdio.h>
#include "backlash_validation.inc"
extern void nr_production_log_wait(const char *,int);
NR_API int nr_backlash_begin(void *module,const nr_backlash_profile *p) {
    char detail[120],step[160];
    if(!backlash_validate(module,p,enabled,detail,sizeof(detail))){
        sprintf_s(step,sizeof(step),"backlash_check_failed %s",detail);
        nr_production_log_wait(step,18);
        return NR_UNSUPPORTED;
    }
    nr_production_log_wait("backlash_profile_enabled",0);
    image=module;policy=*p;enabled=1;return NR_PENDING;
}
static void publish(nr_backlash_status *s) {
    AcquireSRWLockExclusive(&lock);
    if(s->source_epoch!=published.source_epoch || s->ready!=published.ready || s->eligible_mask!=published.eligible_mask || s->known_mask!=published.known_mask || s->active_mask!=published.active_mask ||
       memcmp(s->groups,published.groups,sizeof(s->groups)))revision++;
    s->revision=revision;published=*s;ReleaseSRWLockExclusive(&lock);
}
void nr_backlash_set_ready(int ready) {
    if(!enabled || ready)return;AcquireSRWLockExclusive(&lock);published.ready=0;published.known_mask=published.active_mask=0;published.revision=++revision;ReleaseSRWLockExclusive(&lock);
}
int nr_backlash_rotate_binding(const nr_actor_binding *before,const nr_actor_binding *after,int commit) {
    if(!enabled || !owner.key)return NR_APPLIED;
    if(owner.key!=before->key || owner.epoch!=before->epoch)return NR_STALE;
    if(commit) {
        owner=*after;source_epoch++;
        if(before->container!=after->container){installed=owned_scope=0;memset(markers,0,sizeof(markers));memset(group_generation,0,sizeof(group_generation));}
        nr_backlash_set_ready(0);
    }
    return NR_APPLIED;
}
int nr_backlash_new_run(const nr_actor_binding *current) {
    uint32_t i;uint64_t loaded;unsigned char row[1024];
    if(enabled && owner.container==current->container)for(i=0;i<5;i++)if(owned_scope&(1U<<i)) {
        if(nr_provider_effect_row(9600201+(int32_t)i,&loaded,row)!=NR_APPLIED || memcmp(row,policy.rows[5+i],1024) ||
           nr_route_remove_loaded_effect(current,9600201+(int32_t)i,16,loaded)!=NR_APPLIED)return NR_STALE;
    }
    AcquireSRWLockExclusive(&lock);memset(&owner,0,sizeof(owner));installed=owned_scope=eligible=0;source_epoch++;last_call=0;
    memset(markers,0,sizeof(markers));memset(group_generation,0,sizeof(group_generation));memset(&published,0,sizeof(published));revision++;
    ReleaseSRWLockExclusive(&lock);
    return NR_APPLIED;
}
static int listener_current(const nr_actor_binding *a,uint32_t i) {
    unsigned char raw[1024];return (installed&(1U<<i)) && nr_isolated_snapshot(a,52+i,raw)==NR_APPLIED && !memcmp(raw,policy.rows[i],1024);
}
void nr_backlash_observe(const nr_lineage_record *call,const nr_effect_point *p) {
    nr_actor_source actual;nr_provider_sources source;uint32_t i,g;uint64_t row;float remaining;unsigned char raw[1024];
    if(!enabled || !call || !p || call->entry.kind!=22 || call->state!=NR_CALL_RETURNED || !(call->return_value&255) ||
       !call->entry.stack_readable || call->entry.stack[0]!=(uint64_t)(uintptr_t)image+0x3c8082 || !owner.key)return;
    if(p->effect_id<9600201 || p->effect_id>9600205 || p->source!=16 || !p->local_actor || (p->status&15)!=15 || p->matches!=1 || p->row!=p->loaded_row)return;
    i=(uint32_t)p->effect_id-9600201;g=group_of[i];
    if(!(eligible&(1U<<g)) || call->entry.thread!=owner.game_thread_id || call->entry.args[0]!=(uint64_t)(uintptr_t)owner.actor ||
       call->entry.args[2]!=(uint64_t)(uintptr_t)owner.actor || !nr_route_actor_valid(&owner) || !listener_current(&owner,i))return;
    nr_provider_actor_read(&actual);nr_provider_sources_read(&source);
    if(!actual.status || actual.epoch!=owner.epoch || actual.actor!=(uint64_t)(uintptr_t)owner.actor || source.process_started!=started ||
       !source.account_status || source.steam_id!=steam || nr_provider_account_now()!=steam || GetTickCount64()-source.uptime_ms>=2500 ||
       nr_provider_effect_row(p->effect_id,&row,raw)!=NR_APPLIED || row!=p->row || memcmp(raw,policy.rows[5+i],1024) ||
       !copy(&remaining,p->node+0x4c,4) || !isfinite(remaining) || remaining<=0 || remaining>20)return;
    if(!call->call_id || call->call_id<=markers[i].call)return;
    /* Successful actual native cycle application is the refresh fact. Polling
     * never creates a generation or resets a deadline. */
    markers[i].last_remaining=remaining;markers[i].node=p->node;markers[i].call=call->call_id;markers[i].expiry=call->return_ms+(uint64_t)floorf(remaining*1000);
    group_generation[g]++;last_call=call->call_id;
}
int nr_backlash_phase(const nr_actor_binding *a,uint64_t process,uint64_t account) {
    nr_backlash_status s={0};nr_equipment_source gear;nr_marker_item items[6];uint64_t epoch,at,next,loaded[10],nodes[10]={0},row;
    uint32_t seen[10]={0},i,j,g,flags,walked=0,tags[3]={9870026,9870020,9870029},new_eligible=0;int32_t id,source;float remaining;unsigned char raw[1024];nr_scalar_field empty={0};int result=NR_STALE;
    s.abi=1;s.enabled=(uint32_t)enabled;s.process_started=process;s.source_epoch=source_epoch;s.steam_id=account;s.read_ms=GetTickCount64();s.last_call_id=last_call;s.reason=1;
    if(!enabled)return NR_APPLIED;
    if(!a || !nr_scheduler_on_observed_phase() || !nr_admitted_thread() || !nr_route_actor_valid(a) || nr_provider_account_now()!=account)goto done;
    s.actor_key=a->key;s.actor_epoch=a->epoch;
    if(owner.key && (owner.key!=a->key || owner.epoch!=a->epoch))goto done;
    owner=*a;started=process;steam=account;s.reason=2;
    if(nr_provider_equipment_at_event(&gear)!=NR_APPLIED || gear.actor!=(uint64_t)(uintptr_t)a->actor || gear.actor_epoch!=a->epoch || nr_creation_marker_items(gear.actor,gear.handles,items,&epoch)!=NR_APPLIED)goto done;
    for(i=0;i<6;i++)if(items[i].definition && items[i].handle!=UINT32_MAX)for(j=0;j<3;j++)for(g=0;g<3;g++)if(items[i].attachments[j]==(int32_t)tags[g])new_eligible|=1U<<g;
    eligible=new_eligible;s.eligible_mask=eligible;s.reason=3;
    /* Native passive pairs: read actual game nodes, never install a second listener. */
    if(nr_provider_effect_row(9694230,loaded,raw)==NR_APPLIED){
        if(!copy(&at,(uint64_t)(uintptr_t)a->container+8,8))goto done;
        uint32_t present=0;
        while(at && walked++<4096){
            if(!copy(&next,at+0x38,8) || next==at || !copy(&id,at+8,4))goto done;
            if(id>=9694230 && id<9694233)present|=1u<<(id-9694230);
            if(id>=9694240 && id<9694243)nodes[5+id-9694240]=at;
            at=next;
        }
        if(at)goto done;
        for(g=0;g<3;g++){
            nr_backlash_group *v=s.groups+g;
            uint64_t node=nodes[5+g];
            if(!node){
                memset(markers+g,0,sizeof(markers[g]));
                if((eligible&~present)&(1u<<g)){v->reason=3;continue;}
                v->state=1;
            }else{
                if(!copy(&remaining,node+0x4c,4) || !isfinite(remaining) || remaining<=0 || remaining>20 ||
                   !copy(&flags,node+0x68,4) || (flags&0x800c0003U))continue;
                if(markers[g].node!=node || remaining>markers[g].last_remaining+0.01f){
                    markers[g].node=node;group_generation[g]++;
                    markers[g].expiry=s.read_ms+(uint64_t)ceilf(remaining*1000);
                }
                markers[g].last_remaining=remaining;
                v->state=2;v->remaining=remaining;v->marker_id=9694240+g;
                v->expires_ms=markers[g].expiry;s.active_mask|=1u<<g;
            }
            v->generation=group_generation[g];s.known_mask|=1u<<g;
        }
        s.ready=1;s.reason=0;result=NR_APPLIED;goto done;
    }
    if(!eligible && !installed && !owned_scope) {
        for(g=0;g<3;g++){s.groups[g].state=1;s.groups[g].generation=group_generation[g];}
        s.known_mask=7;s.ready=1;s.reason=0;result=NR_APPLIED;goto done;
    }
    for(i=0;i<10;i++)if(nr_provider_effect_row(9600196+(int32_t)i,loaded+i,raw)!=NR_APPLIED || memcmp(raw,policy.rows[i],1024))goto done;
    if(!copy(&at,(uint64_t)(uintptr_t)a->container+8,8))goto done;
    while(at && walked++<4096) {
        if(!copy(&next,at+0x38,8) || next==at || !copy(&id,at+8,4))goto done;
        if(id>=9600196 && id<=9600205) {
            i=(uint32_t)id-9600196;
            if(++seen[i]!=1 || !copy(&source,at+0x78,4) || source!=16 || !copy(&row,at,8))goto done;
            nodes[i]=at;
            if(i<5) {
                uint64_t owned_node,owned_row;
                if(!listener_current(a,i) || nr_isolated_node_identity(a,52+i,&owned_node,&owned_row)!=NR_APPLIED || owned_node!=at || owned_row!=row)goto done;
            } else if(!(owned_scope&(1U<<(i-5))) || row!=loaded[i])goto done;
        }
        at=next;
    }
    if(at)goto done;
    if(nr_reserve_backlash_slots(a->key,a->epoch)!=NR_APPLIED)goto done;
    for(i=0;i<5;i++) {
        g=group_of[i];
        if(!(eligible&(1U<<g))) {
            if((installed&(1U<<i)) && nr_isolated_remove(a,52+i)!=NR_APPLIED)goto done;
            installed&=~(1U<<i);
            if(nodes[5+i] && nr_route_remove_loaded_effect(a,9600201+(int32_t)i,16,loaded[5+i])!=NR_APPLIED)goto done;
            memset(markers+i,0,sizeof(markers[i]));continue;
        }
        if(!(installed&(1U<<i))) {
            if(nr_isolated_upsert(a,52+i,9600196+(int32_t)i,16,&empty,0)!=NR_APPLIED)goto done;
            installed|=1U<<i;owned_scope|=1U<<i;
        }
    }
    for(g=0;g<3;g++){s.groups[g].state=1;s.groups[g].generation=group_generation[g];s.known_mask|=1U<<g;}
    for(i=0;i<5;i++) {
        nr_backlash_group *v;s.reason=4;g=group_of[i];v=s.groups+g;
        if(!(eligible&(1U<<g)))continue;
        if(!nodes[5+i]){memset(markers+i,0,sizeof(markers[i]));continue;}
        if(!copy(&flags,nodes[5+i]+0x68,4) || !copy(&remaining,nodes[5+i]+0x4c,4) || !isfinite(remaining) || remaining>20)goto done;
        if((flags&0x800c0003U) || remaining<=0)continue;
        /* This node already matched the current actor, loaded marker row,
         * source and owned listener scope. A missed call need not hide it. */
        uint64_t deadline=s.read_ms+(uint64_t)ceilf(remaining*1000);
        if(markers[i].node!=nodes[5+i] || remaining>markers[i].last_remaining+0.01f){
            markers[i].node=nodes[5+i];markers[i].expiry=deadline;
            group_generation[g]++;v->generation=group_generation[g];
        } else if(deadline<markers[i].expiry || markers[i].expiry<=s.read_ms){
            markers[i].expiry=deadline;
        }
        markers[i].last_remaining=remaining;
        if(v->state && markers[i].expiry>v->expires_ms){v->state=2;v->expires_ms=markers[i].expiry;v->remaining=remaining;v->marker_id=9600201+i;}
    }
    for(g=0;g<3;g++)if(s.groups[g].state==2)s.active_mask|=1U<<g;
    s.ready=1;s.reason=0;result=NR_APPLIED;
done:publish(&s);return result;
}
NR_API int nr_backlash_read(nr_backlash_status *out) {
    if(!out)return NR_UNSUPPORTED;AcquireSRWLockShared(&lock);*out=published;ReleaseSRWLockShared(&lock);out->abi=1;out->enabled=(uint32_t)enabled;return NR_APPLIED;
}
