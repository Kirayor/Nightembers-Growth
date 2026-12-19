#define NR_BUILD
#include "flask_source.h"
#include "rune_proc.h"
#include "effect_probe.h"
#include "provider_sources.h"
#include "scheduler.h"
#include "kill_marker.h"
#include "backlash_source.h"
#include <windows.h>
#include <string.h>

static SRWLOCK lock=SRWLOCK_INIT;
static unsigned char *image;
static nr_effect_trace records[NR_EFFECT_HISTORY];
static uint64_t epoch,started,sequence;
static uint32_t active,lost;
static int copy(void *out,uint64_t at,size_t n) {
    if(at<0x10000 || at>=0x800000000000ULL || n>0x800000000000ULL-at)return 0;
    __try {memcpy(out,(const void*)(uintptr_t)at,n);return 1;}
    __except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
static void health(nr_effect_point *p) {
    uint64_t container=0,module=0,again=0;int32_t value[2],later[2];
    if(copy(&container,p->actor+0x1b8,8) && copy(&module,container,8) &&
       copy(value,module+0x140,8) && value[0]>=0 && value[1]>0 && value[0]<=value[1] &&
       copy(later,module+0x140,8) && !memcmp(value,later,8) && copy(&again,p->actor+0x1b8,8) && again==container &&
       copy(&again,container,8) && again==module){p->hp_status=1;p->hp=value[0];p->max_hp=value[1];}
}
static int node(nr_effect_point *p,uint64_t target) {
    uint64_t first=0,at=0,next=0,again=0,found=0;uint32_t i;int32_t id,source;
    if(!copy(&first,p->container+8,8))return 0;at=first;
    for(i=0;at && i<4096;i++) {
        if(!copy(&id,at+8,4) || !copy(&source,at+0x78,4) || !copy(&next,at+0x38,8) || next==at)return 0;
        if(target?at==target:id==p->effect_id && source==p->source){found=at;p->matches++;p->effect_id=id;p->source=source;}
        at=next;
    }
    if(at || p->matches!=1 || !copy(&again,p->container+8,8) || again!=first)return 0;
    p->node=found;return 1;
}
void nr_effect_probe_begin(void *module,int enabled) {
    nr_provider_sources source;(void)nr_provider_sources_read(&source);
    AcquireSRWLockExclusive(&lock);image=module;epoch++;started=source.process_started;sequence=lost=0;active=(uint32_t)enabled;
    memset(records,0,sizeof(records));ReleaseSRWLockExclusive(&lock);
}
void nr_effect_probe_end(void){AcquireSRWLockExclusive(&lock);active=0;ReleaseSRWLockExclusive(&lock);}
void nr_effect_probe_snapshot(nr_lineage_record *v,int after) {
    nr_actor_source owner;nr_effect_point point={0};unsigned char row[1024],check[16];uint64_t address=0,again=0,out[2];
    uint32_t kind=v->entry.kind;int found=0;
    (void)nr_provider_actor_read(&owner);if(!owner.status)goto done;
    point.actor=owner.actor;point.container=owner.container;point.status=1;
    if(kind==18 || kind==22) {
        point.effect_id=(int32_t)v->entry.args[1];point.source=kind==22?(int32_t)v->reserved[1]:(int32_t)v->entry.args[2];
        if(v->entry.args[kind==22?2:0]!=owner.actor)goto done;
        point.local_actor=1;found=node(&point,0);
    } else if(kind==19) {
        if(v->context_before.actor!=owner.actor)goto done;
        point.local_actor=1;point.effect_id=(int32_t)v->entry.args[1];point.lookup_out=v->entry.args[0];
        if(after && copy(out,point.lookup_out,16) && copy(check,point.lookup_out,16) && !memcmp(out,check,16)) {
            point.row=out[0];memcpy(&point.lookup_id,(unsigned char*)out+8,4);point.lookup_format=((unsigned char*)out)[12];point.status|=16;
        }
    } else if(kind==20) {
        if(v->entry.args[0]!=owner.container)goto done;point.local_actor=1;
    } else if(kind==21) {
        found=node(&point,v->entry.args[0]);if(!found)goto done;point.local_actor=1;
    } else goto done;
    health(&point);
    if(found) {
        point.status|=2;
        if(copy(&point.row,point.node,8) && copy(&point.node_flags,point.node+0x68,4) &&
           copy(&point.node_hp_bits,point.row+16,4) && copy(&point.node_physical_bits,point.row+56,4) &&
           copy(&again,point.node,8) && again==point.row)point.status|=4;
    }
    if((kind==18 || kind==19 || kind==21 || kind==22) && nr_provider_effect_row(point.effect_id,&address,row)==NR_APPLIED) {
        point.loaded_row=address;memcpy(&point.loaded_hp_bits,row+16,4);memcpy(&point.loaded_physical_bits,row+56,4);point.status|=8;
    }
done:
    if(after)memcpy(v->item_after.raw,&point,sizeof(point));else memcpy(v->item_before.raw,&point,sizeof(point));
}
void nr_effect_probe_observe(const nr_lineage_record *v) {
    nr_effect_trace value={0};
    if(v->entry.kind==22){nr_effect_point point;memcpy(&point,v->item_after.raw,sizeof(point));nr_backlash_observe(v,&point);nr_rune_proc_observe(v,&point);}
    if(v->entry.kind==22)nr_flask_observe(v);
    memcpy(&value.before,v->item_before.raw,sizeof(value.before));memcpy(&value.after,v->item_after.raw,sizeof(value.after));
    if(!value.before.local_actor && !value.after.local_actor){if(v->entry.kind==22)nr_marker_observe(v,&value.after);return;}
    value.call_id=v->call_id;value.parent_id=v->parent_id;value.entered_ms=v->entry.monotonic_ms;value.returned_ms=v->return_ms;
    if(v->entry.stack_readable && v->entry.stack[0]>(uint64_t)(uintptr_t)image && v->entry.stack[0]<(uint64_t)(uintptr_t)image+0x7c5d600)
        value.caller=v->entry.stack[0]-(uint64_t)(uintptr_t)image;
    value.return_value=v->return_value;
    value.kind=v->entry.kind;value.thread=v->entry.thread;value.state=v->state;
    value.observed_phase=(uint32_t)nr_scheduler_on_observed_phase();value.return_f32_bits=v->reserved[0];
    AcquireSRWLockExclusive(&lock);value.sequence=++sequence;records[(sequence-1)%NR_EFFECT_HISTORY]=value;
    if(v->state!=NR_CALL_RETURNED)lost=1;ReleaseSRWLockExclusive(&lock);
    if(v->entry.kind==22)nr_marker_observe(v,&value.after);
}
static void read_page(uint64_t after,nr_effect_header *out,nr_effect_trace *items,uint32_t capacity,uint32_t abi) {
    uint64_t first,i;memset(out,0,sizeof(*out));out->abi=abi;out->record_size=sizeof(nr_effect_trace);out->read_ms=GetTickCount64();
    AcquireSRWLockShared(&lock);out->active=active;out->epoch=epoch;out->process_started=started;out->lost=lost;
    first=sequence>NR_EFFECT_HISTORY?sequence-NR_EFFECT_HISTORY+1:1;out->first_sequence=first;out->last_sequence=sequence;
    if(after>=first){if(after==UINT64_MAX)goto done;first=after+1;}
    for(i=first;i<=sequence && out->count<capacity;i++)items[out->count++]=records[(i-1)%NR_EFFECT_HISTORY];
done:ReleaseSRWLockShared(&lock);
}
NR_API int nr_effect_probe_read(uint64_t after,nr_effect_packet *out) {
    nr_effect_header header;if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));read_page(after,&header,out->records,8,1);memcpy(out,&header,sizeof(header));return NR_APPLIED;
}
NR_API int nr_effect_probe_read_bulk(uint64_t after,nr_effect_bulk_packet *out) {
    if(!out)return NR_UNSUPPORTED;read_page(after,&out->header,out->records,NR_EFFECT_BULK_PAGE,2);return NR_APPLIED;
}
