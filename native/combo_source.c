#define NR_BUILD
#include "combo_source.h"
#include "scheduler.h"
#include "provider_sources.h"
#include "combo_route.inc"
#include "source_witness.h"
#include <windows.h>
#include <string.h>
#include <math.h>
static SRWLOCK combo_lock=SRWLOCK_INIT;
static nr_combo_profile policy;static nr_actor_binding owner;static nr_combo_status published;
static unsigned char *image;static int enabled,installed,owned_scope;
static uint64_t scope_epoch=1,revision;
static int copy(void *to,uint64_t at,size_t size) {
    if(at<0x10000 || at>=0x800000000000ULL || size>0x800000000000ULL-at)return 0;
    __try{memcpy(to,(void*)(uintptr_t)at,size);return 1;}__except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
static uint32_t word(const void *p){uint32_t v;memcpy(&v,p,4);return v;}
static uint16_t half(const void *p){uint16_t v;memcpy(&v,p,2);return v;}
static int neutral(const unsigned char *row) {
    const uint32_t rates[]={16,20,24,56,60,64,68,476};uint32_t i;
    for(i=0;i<8;i++)if(word(row+rates[i])!=0x3f800000)return 0;
    return half(row+0x156)==305 && (int32_t)word(row+260)==-1 && (int32_t)word(row+292)==-1 &&
        (int32_t)word(row+296)==-1 && (int32_t)word(row+300)==-1 && !(int32_t)word(row+780);
}
NR_API int nr_combo_begin(void *module,const nr_combo_profile *p) {
    uint32_t i;const int32_t thresholds[]={17,30,45};float duration;
    if(enabled || !module || !p || p->magic!=0x4e52434f || p->abi!=1 || p->image_size!=0x7c5d600 || p->pe_timestamp!=0x69e0dc2a ||
       p->source!=16 || p->reserved || p->listener_base!=9600190 || p->marker_base!=9600193)return NR_UNSUPPORTED;
    for(i=0;i<6;i++) {
        const unsigned char *r=p->rows[i];memcpy(&duration,r+8,4);
        if(!neutral(r) || (i<3?(half(r+0x13e)!=20 || duration!=-1 || (int32_t)word(r+0x174)!=(int32_t)(p->marker_base+i) ||
            (int32_t)word(r+0x178)!=thresholds[i]):(half(r+0x13e)!=120 || duration!=1.5f || (int32_t)word(r+0x174)!=-1)))return NR_UNSUPPORTED;
    }
    for(i=0;i<sizeof(combo_route_anchors)/sizeof(combo_route_anchors[0]);i++)
        if(!nr_source_matches(module,combo_route_anchors[i].rva,combo_route_anchors[i].bytes,combo_route_anchors[i].size))return NR_UNSUPPORTED;
    image=module;policy=*p;enabled=1;return NR_PENDING;
}
static void publish(nr_combo_status *s) {
    AcquireSRWLockExclusive(&combo_lock);
    if(s->source_epoch!=published.source_epoch || s->ready!=published.ready || s->stage!=published.stage || s->eligible!=published.eligible)revision++;
    s->revision=revision;published=*s;ReleaseSRWLockExclusive(&combo_lock);
}
void nr_combo_set_ready(int ready) {
    if(!enabled || ready)return;
    AcquireSRWLockExclusive(&combo_lock);if(published.ready){published.ready=0;published.stage=UINT32_MAX;published.revision=++revision;}
    published.read_ms=GetTickCount64();ReleaseSRWLockExclusive(&combo_lock);
}
int nr_combo_rotate_binding(const nr_actor_binding *before,const nr_actor_binding *after,int commit) {
    if(!enabled || !owner.key)return NR_APPLIED;
    if(owner.key!=before->key || owner.epoch!=before->epoch)return NR_STALE;
    if(commit){owner=*after;scope_epoch++;if(before->container!=after->container)installed=owned_scope=0;nr_combo_set_ready(0);}
    return NR_APPLIED;
}
int nr_combo_new_run(const nr_actor_binding *current) {
    uint32_t i;uint64_t loaded;unsigned char row[1024];
    /* Retained current containers can still contain original-row successors
     * from our previous listeners. Clear them before forgetting ownership. */
    if(enabled && owned_scope && owner.container==current->container)for(i=3;i<6;i++) {
        if(nr_provider_effect_row((int32_t)(policy.listener_base+i),&loaded,row)!=NR_APPLIED || memcmp(row,policy.rows[i],1024) ||
           nr_route_remove_loaded_effect(current,(int32_t)(policy.listener_base+i),16,loaded)!=NR_APPLIED)return NR_STALE;
    }
    memset(&owner,0,sizeof(owner));installed=owned_scope=0;scope_epoch++;
    AcquireSRWLockExclusive(&combo_lock);memset(&published,0,sizeof(published));revision++;ReleaseSRWLockExclusive(&combo_lock);
    return NR_APPLIED;
}
int nr_combo_phase(const nr_actor_binding *a,uint64_t process,uint64_t steam) {
    nr_combo_status s={0};nr_equipment_source gear;nr_marker_item items[6];uint64_t epoch,loaded[6],nodes[6]={0},rows[6]={0},at,next,group,back,count;
    uint32_t seen[6]={0},i,j,walked=0,flags;int32_t id,source,counter;unsigned char raw[1024];nr_scalar_field unused={0};int result=NR_STALE;
    s.abi=1;s.enabled=(uint32_t)enabled;s.process_started=process;s.steam_id=steam;s.source_epoch=scope_epoch;s.read_ms=GetTickCount64();s.stage=UINT32_MAX;s.counter_value=UINT64_MAX;s.reason=1;
    if(!enabled)return NR_APPLIED;
    if(!a || !nr_scheduler_on_observed_phase() || !nr_admitted_thread() || !nr_route_actor_valid(a) || nr_provider_account_now()!=steam)goto done;
    s.actor_key=a->key;s.actor_epoch=a->epoch;
    if(owner.key && (owner.key!=a->key || owner.epoch!=a->epoch)){s.reason=2;goto done;}
    owner=*a;s.reason=3;
    if(nr_provider_equipment_at_event(&gear)!=NR_APPLIED || gear.actor!=(uint64_t)(uintptr_t)a->actor || gear.actor_epoch!=a->epoch ||
       nr_creation_marker_items(gear.actor,gear.handles,items,&epoch)!=NR_APPLIED)goto done;
    for(i=0;i<6;i++)if(items[i].domain_key && items[i].domain_revision)for(j=0;j<3;j++)
        if((items[i].attachments[j]>=9801138 && items[i].attachments[j]<=9801143) || items[i].attachments[j]==9870021)s.eligible=1;
    s.reason=4;
    for(i=0;i<6;i++)if(nr_provider_effect_row((int32_t)(policy.listener_base+i),loaded+i,raw)!=NR_APPLIED || memcmp(raw,policy.rows[i],1024))goto done;
    if(!copy(&at,(uint64_t)(uintptr_t)a->container+8,8))goto done;
    while(at && walked++<4096) {
        if(!copy(&next,at+0x38,8) || next==at || !copy(&id,at+8,4))goto done;
        if(id>=(int32_t)policy.listener_base && id<(int32_t)policy.listener_base+6) {
            i=(uint32_t)id-policy.listener_base;
            if(++seen[i]!=1 || !copy(&source,at+0x78,4) || source!=16 || !copy(rows+i,at,8))goto done;
            nodes[i]=at;
            if(i<3) {
                uint64_t owned_node,owned_row;
                if(!installed || nr_isolated_node_identity(a,57+i,&owned_node,&owned_row)!=NR_APPLIED || owned_node!=at || owned_row!=rows[i] ||
                   nr_isolated_snapshot(a,57+i,raw)!=NR_APPLIED || memcmp(raw,policy.rows[i],1024))goto done;
                s.listener_mask|=1U<<i;
            } else {
                if(!owned_scope || rows[i]!=loaded[i] || !copy(&flags,at+0x68,4) || !copy(s.marker_remaining+i-3,at+0x4c,4) || !isfinite(s.marker_remaining[i-3]))goto done;
                if(!(flags&0x800c0003U) && s.marker_remaining[i-3]>0){s.marker_mask|=1U<<(i-3);if(s.stage==UINT32_MAX || i-2>s.stage)s.stage=i-2;}
            }
        }
        at=next;
    }
    if(at)goto done;
    if(!s.eligible) {
        for(i=0;i<3;i++)if(installed && nr_isolated_remove(a,57+i)!=NR_APPLIED)goto done;
        for(i=3;i<6;i++)if(nodes[i] && nr_route_remove_loaded_effect(a,(int32_t)(policy.listener_base+i),16,loaded[i])!=NR_APPLIED)goto done;
        installed=0;s.listener_mask=s.marker_mask=0;s.stage=0;s.ready=1;s.reason=0;result=NR_APPLIED;goto done;
    }
    /* Revival can reuse the container while removing some or all listeners.
     * Only repair holes after a complete walk verified every surviving node. */
    if(s.listener_mask!=7) {
        if(nr_reserve_combo_slots(a->key,a->epoch)!=NR_APPLIED){s.reason=5;goto done;}
        for(i=0;i<3;i++)if(!nodes[i]) {
            s.reason=7+i;
            if(nr_isolated_upsert(a,57+i,(int32_t)(policy.listener_base+i),16,&unused,0)!=NR_APPLIED)goto done;
            installed=owned_scope=1;
            if(nr_isolated_snapshot(a,57+i,raw)!=NR_APPLIED || memcmp(raw,policy.rows[i],1024))goto done;
            s.listener_mask|=1U<<i;
        }
    }
    s.reason=6;
    if(!copy(&group,(uint64_t)(uintptr_t)a->container+0x18,8) || !copy(&back,group,8) || back!=(uint64_t)(uintptr_t)a->container ||
       !copy(&count,group+0x38,8) || count!=10 || !copy(&counter,group+0x10,4) || counter<0)goto done;
    s.counter_value=(uint64_t)counter;if(!s.marker_mask)s.stage=0;
    s.ready=1;s.reason=0;result=NR_APPLIED;
done:publish(&s);return result;
}
NR_API int nr_combo_read(nr_combo_status *out) {
    if(!out)return NR_UNSUPPORTED;AcquireSRWLockShared(&combo_lock);*out=published;ReleaseSRWLockShared(&combo_lock);
    out->abi=1;out->enabled=(uint32_t)enabled;return NR_APPLIED;
}
