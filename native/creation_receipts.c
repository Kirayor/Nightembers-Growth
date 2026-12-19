#define NR_BUILD
#include "creation_receipts.h"
#include "scheduler.h"
#include "kill_marker.h"
#include "transfer_source.h"
#include "inventory_observation.h"
#include "lifecycle_source.h"
#ifndef NR_NO_EQUIPMENT_CENSUS
#include "existing_equipment.h"
#endif
#include <windows.h>
#include <string.h>

typedef struct tracked_creation {
    uint64_t id,version,address,context[6],retained_until;uint32_t handle,definition,added,invalid;
    int32_t attachments[3],skill_id,spells[2],source_custom_id;uint64_t key,revision,bound_version,checked_ms,last_sequence;char uuid[40];
} tracked_creation;
static SRWLOCK lock=SRWLOCK_INIT;
#define NR_CREATION_ITEMS 4096
#define EXPEDITION_PICKUP_ID (1ULL << 52)
static tracked_creation items[NR_CREATION_ITEMS];
static nr_weapon_quality item_quality[NR_CREATION_ITEMS];
static nr_weapon_metadata item_metadata[NR_CREATION_ITEMS];
static nr_creation_receipt receipts[256];
static nr_creation_quality_record quality_records[256];
static nr_creation_claim claims[32];
static unsigned char *image;
static uint64_t epoch,started,sequence,phase_calls;
static uint64_t acknowledged,retired_through,fresh_call_id,fresh_floor,loss_call_id;
static struct {uint64_t call_id,sequence;} scope_entries[64];
static uint32_t item_count,claim_count,rejected,capacity_lost;
static uint32_t next_phase_item;
static void inventory_observation_phase(void);
static void reset_transfer_history(void);
static unsigned char phase_visited[NR_CREATION_ITEMS];
static uint32_t word(const void *p){uint32_t v;memcpy(&v,p,4);return v;}
static uint64_t wide(const void *p){uint64_t v;memcpy(&v,p,8);return v;}
static int copy(void *out,uint64_t at,size_t n) {
    if(at<0x10000 || at>=0x800000000000ULL || n>0x800000000000ULL-at)return 0;
    __try {memcpy(out,(const void*)(uintptr_t)at,n);return 1;}
    __except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
static int same_context(const nr_lineage_record *r) {
    /* Bits 32/64 describe optional diagnostic copies. Only the five
     * verified roots and the derived inventory pointer establish context. */
    return (r->context_before.readable&31)==31 && (r->context_after.readable&31)==31 &&
        !memcmp(&r->context_before,&r->context_after,48);
}
static int item_ok(const nr_lineage_item *v){return v->readable==7 && v->address && word(v->raw+8)!=UINT32_MAX;}
static int context_matches(const tracked_creation *v,const nr_lineage_record *r) {
    return same_context(r) && !memcmp(v->context,&r->context_after,48);
}
static tracked_creation *find(uint32_t handle,uint64_t address) {
    uint32_t i;for(i=0;i<item_count;i++)if(items[i].handle==handle && items[i].address==address && !items[i].invalid)return items+i;
    return NULL;
}
static tracked_creation *creation_slot(void) {
    uint64_t consumed=acknowledged>retired_through?acknowledged:retired_through;
    uint32_t i;
    uint64_t now=GetTickCount64();
    for(i=0;i<item_count;i++)
        if(items[i].invalid && now>=items[i].retained_until && items[i].last_sequence<=consumed && !nr_transfer_holds_creation(items[i].id))return items+i;
    return item_count<NR_CREATION_ITEMS?items+item_count++:NULL;
}
static void invalidate(tracked_creation *v,uint32_t reason) {
    uint64_t first=sequence>256?sequence-255:1,i;
    if(!v->invalid && v->key && v->bound_version==v->version && reason==NR_CREATION_CHANGED)
        v->retained_until=GetTickCount64()+1000;
    v->invalid=1;v->checked_ms=0;
    for(i=first;i<=sequence;i++)if(receipts[(i-1)%256].creation_id==v->id) {
        receipts[(i-1)%256].state=NR_CREATION_INVALID;receipts[(i-1)%256].reason=reason;
        receipts[(i-1)%256].mapped=0;quality_records[(i-1)%256].checked_ms=0;
    }
}
static void emit(tracked_creation *v,const nr_lineage_record *r,uint32_t kind,uint32_t before) {
    uint64_t consumed=acknowledged>retired_through?acknowledged:retired_through;
    if(sequence-consumed>=256){capacity_lost++;loss_call_id=r->call_id;invalidate(v,NR_CREATION_CAPACITY);return;}
    nr_creation_receipt *out=&receipts[sequence++%256];memset(out,0,sizeof(*out));
    memset(&quality_records[(sequence-1)%256],0,sizeof(quality_records[0]));
    out->sequence=sequence;out->creation_id=v->id;out->native_version=v->version;out->kind=kind;
    out->occurred_ms=r->return_ms;out->address=v->address;out->actor=v->context[4];out->handle=v->handle;
    out->before_definition=before;out->definition=v->definition;out->reason=NR_CREATION_UNADMITTED;
    memcpy(out->attachments,v->attachments,12);
    v->last_sequence=sequence;
}
void nr_creation_begin(void *module) {
    FILETIME creation,exit,kernel,user;ULARGE_INTEGER ticks;
    nr_provider_begin(module);
    AcquireSRWLockExclusive(&lock);image=module;epoch++;sequence=phase_calls=0;item_count=claim_count=rejected=capacity_lost=0;
    memset(items,0,sizeof(items));memset(receipts,0,sizeof(receipts));started=0;
    memset(quality_records,0,sizeof(quality_records));
    reset_transfer_history();
    acknowledged=retired_through=fresh_call_id=loss_call_id=0;fresh_floor=1;memset(scope_entries,0,sizeof(scope_entries));
    if(GetProcessTimes(GetCurrentProcess(),&creation,&exit,&kernel,&user)){ticks.LowPart=creation.dwLowDateTime;ticks.HighPart=creation.dwHighDateTime;started=ticks.QuadPart;}
    ReleaseSRWLockExclusive(&lock);
}
void nr_creation_end(void) {
    uint32_t i;AcquireSRWLockExclusive(&lock);image=NULL;claim_count=0;
    for(i=0;i<item_count;i++)invalidate(items+i,NR_CREATION_SOURCE_LOST);
    ReleaseSRWLockExclusive(&lock);
}
void nr_creation_observe(const nr_lineage_record *r) {
    uint32_t handle,i,kind=r->entry.kind,before;uint64_t caller;
    tracked_creation *v;
    AcquireSRWLockExclusive(&lock);
    if(!image)goto done;
    if(r->state!=NR_CALL_RETURNED) {
        /* Missing/abandoned observations cannot preserve a provenance chain. */
        for(i=0;i<item_count;i++)invalidate(items+i,NR_CREATION_SOURCE_LOST);
        rejected++;goto done;
    }
    caller=r->entry.stack_readable?r->entry.stack[0]-(uint64_t)(uintptr_t)image:0;
    if(kind==12 && item_ok(&r->item_after)) {
        handle=word(r->item_after.raw+8);
        for(i=0;i<item_count;i++)if(items[i].handle==handle && !items[i].invalid)invalidate(items+i,NR_CREATION_CHANGED);
        if(caller!=0x6a091a || r->parent_id || r->depth || !same_context(r) || r->entry.args[0]!=r->context_after.item_manager ||
           !(r->readable&0x20) || r->input_after!=handle || word(r->item_after.raw+12)!=(uint32_t)r->entry.args[2]){rejected++;goto done;}
        v=creation_slot();
        if(!v){capacity_lost++;loss_call_id=r->call_id;goto done;}
        memset(v,0,sizeof(*v));v->id=r->call_id;v->address=r->item_after.address;v->handle=handle;
        v->definition=word(r->item_after.raw+12);memcpy(v->context,&r->context_after,48);goto done;
    }
    if(kind!=11 && kind!=15)goto done;
    if(!item_ok(&r->item_after)) {
        if(kind==15)for(i=0;i<item_count;i++)if(items[i].address==r->entry.args[0])invalidate(items+i,NR_CREATION_CHANGED);
        goto done;
    }
    handle=word(r->item_after.raw+8);v=find(handle,r->item_after.address);if(!v)goto done;
    if(kind==11) {
        if(v->added)goto done;
        if(nr_transfer_pending_handle(handle))goto done;
        if(caller!=0x7f98ad || r->parent_id || r->depth || !context_matches(v,r) || r->entry.args[0]!=v->context[2] ||
           !item_ok(&r->item_before) || r->item_before.address!=v->address || (r->readable&0xbb)!=0xbb ||
           r->input_before!=handle || r->input_after!=handle || r->status_before || r->status_after || r->entry.args[2]!=1 || r->return_value>=4096 ||
           !r->returned_entry_readable || word(r->returned_entry)!=handle || word(r->returned_entry+4)!=v->definition ||
           word(r->returned_entry+8)!=1 || word(r->item_after.raw+12)!=v->definition ||
           memcmp(r->item_before.raw+32,r->item_after.raw+32,12)){rejected++;invalidate(v,NR_CREATION_CHANGED);goto done;}
        v->added=1;v->version=1;v->skill_id=(int32_t)word(r->item_after.raw+0x1c);
        /* Native slot getter reads item + 0x2c + 4 * slot for slots zero and one. */
        memcpy(v->spells,r->item_after.raw+0x2c,sizeof(v->spells));
        v->source_custom_id=(int32_t)word(r->item_after.raw+0x44);
        memcpy(v->attachments,r->item_after.raw+32,12);emit(v,r,1,UINT32_MAX);
    } else {
        before=word(r->item_before.raw+12);
        if(!v->added || before==word(r->item_after.raw+12))goto done;
        if(caller!=0x6a1520 || r->parent_id || r->depth || !context_matches(v,r) || !item_ok(&r->item_before) ||
           r->item_before.address!=v->address || r->entry.args[0]!=v->address || before!=v->definition ||
           memcmp(r->item_before.raw,r->item_after.raw,12) || memcmp(r->item_before.raw+16,r->item_after.raw+16,0xf8) ||
           memcmp(v->attachments,r->item_after.raw+32,12)){rejected++;invalidate(v,NR_CREATION_CHANGED);goto done;}
        /* Do not publish the new weapon definition alongside the old cached quality. */
        memset(&item_quality[v-items],0,sizeof(item_quality[0]));
        memset(&item_metadata[v-items],0,sizeof(item_metadata[0]));
        v->definition=word(r->item_after.raw+12);v->version++;v->checked_ms=0;emit(v,r,2,before);
        /* All previous phase checks and domain mappings must be renewed. */
        for(i=0;i<256;i++)if(receipts[i].creation_id==v->id){receipts[i].state=0;receipts[i].reason=NR_CREATION_UNADMITTED;receipts[i].mapped=0;quality_records[i].checked_ms=0;}
    }
done:ReleaseSRWLockExclusive(&lock);
}
static int check_current(const tracked_creation *v,int *busy) {
    uint64_t c[6]={0},again[6]={0},ptr=0,array,address;unsigned char raw[0x108],raw_again[0x108],header[80],header_again[80],entry[20],entry_again[20];
    uint32_t status,primary,alternate,i,matches=0;
    /* Independently traverse the globals, manager slot and bounded inventory.
     * No caller-provided pointer or saved raw snapshot authorizes this read. */
    if(!copy(c,(uint64_t)(uintptr_t)image+0x3c078d0,8) || !copy(c+1,c[0]+8,8) || !c[1] ||
       !copy(c+3,(uint64_t)(uintptr_t)image+0x3c0f0a8,8) || !copy(c+4,c[3]+0x174e8,8) ||
       !copy(c+5,(uint64_t)(uintptr_t)image+0x3c131c8,8))return 0;
    c[2]=c[1]+0x1d8;if(memcmp(c,v->context,48))return 0;
    if(!copy(&ptr,c[5]+8+(size_t)(v->handle&0xffff)*8,8) || ptr!=v->address || !copy(raw,ptr,sizeof(raw)) ||
       wide(raw)!=(uint64_t)(uintptr_t)image+0x2c32488 || word(raw+8)!=v->handle || word(raw+12)!=v->definition ||
       memcmp(raw+32,v->attachments,12) || (int32_t)word(raw+0x1c)!=v->skill_id ||
       (int32_t)word(raw+0x44)!=v->source_custom_id ||
       !copy(header,c[2]+0x1c8,80) || !copy(&status,c[2]+0x304,4))return 0;
    if(status){if(busy)*busy=1;return 0;}
    primary=word(header+0x1c);alternate=word(header+0xc);if(primary>4096 || alternate>4096 || primary+alternate>4096)return 0;
    for(i=0;i<primary+alternate;i++) {
        array=wide(header+(i<primary?0x40:0x30));address=array+(size_t)(i<primary?i:i-primary)*20;
        if(!copy(entry,address,20))return 0;
        if(word(entry)==v->handle) {
            if(word(entry+8)!=1 || word(entry+4)!=v->definition || !copy(entry_again,address,20) || memcmp(entry,entry_again,20))return 0;
            matches++;
        }
    }
    if(matches!=1 || !copy(raw_again,ptr,sizeof(raw_again)) || memcmp(raw,raw_again,sizeof(raw)) ||
       !copy(header_again,c[2]+0x1c8,80) || memcmp(header,header_again,80) || !copy(&status,c[2]+0x304,4) || status ||
       !copy(&array,c[5]+8+(size_t)(v->handle&0xffff)*8,8) || array!=ptr)return 0;
    if(!copy(again,(uint64_t)(uintptr_t)image+0x3c078d0,8) || !copy(again+1,again[0]+8,8) ||
       !copy(again+3,(uint64_t)(uintptr_t)image+0x3c0f0a8,8) || !copy(again+4,again[3]+0x174e8,8) ||
       !copy(again+5,(uint64_t)(uintptr_t)image+0x3c131c8,8))return 0;
    again[2]=again[1]+0x1d8;return !memcmp(c,again,48);
}
static int current(const tracked_creation *v){return check_current(v,NULL);}
static int recontextualize_current(tracked_creation *v,int *busy) {
    tracked_creation next=*v;nr_actor_source actual;
    /* A consumed native incarnation can survive actor/player-data rebuilding.
     * Never read a saved graph pointer: all paths start at current globals.
     * Manager + full-generation handle + exact object + captured birth history
     * remain the identity; definition/attachments are additional fences only. */
    if(!v->key || !v->revision || v->bound_version!=v->version || v->last_sequence>acknowledged ||
       !copy(next.context,(uint64_t)(uintptr_t)image+0x3c078d0,8) || !copy(next.context+1,next.context[0]+8,8) ||
       !copy(next.context+3,(uint64_t)(uintptr_t)image+0x3c0f0a8,8) || !copy(next.context+4,next.context[3]+0x174e8,8) ||
       !copy(next.context+5,(uint64_t)(uintptr_t)image+0x3c131c8,8) || next.context[5]!=v->context[5])return 0;
    next.context[2]=next.context[1]+0x1d8;nr_provider_actor_read(&actual);
    if(!actual.status || actual.actor!=next.context[4] || !check_current(&next,busy))return 0;
    memcpy(v->context,next.context,sizeof(v->context));return 1;
}
NR_API void nr_creation_phase(uint64_t run_ms,uint32_t thread,uint32_t group) {
    nr_capture_status source;nr_equipment_source equipment;uint64_t first,j,stamp=GetTickCount64();uint32_t i,k,attempt=0,priority=0,visited=0,remaining=0;int admitted;
    (void)run_ms;(void)group;if(thread!=GetCurrentThreadId())return;
    /* Lock order is hook -> receipt. Never acquire hook_lock under lock. */
    (void)nr_hook_capture_status(&source);(void)nr_provider_equipment_read(&equipment);admitted=nr_scheduler_on_observed_phase();
    AcquireSRWLockExclusive(&lock);phase_calls++;first=sequence>256?sequence-255:1;
    memset(phase_visited,0,sizeof(phase_visited));
    /* Bounded read-only work. Selected hands get first service; a rotating
     * item always precedes claims, so a repeated claim backlog cannot starve
     * the table. Unvisited checks expire normally rather than renewing stale
     * data. No write admission follows from this scheduling policy. */
    while(item_count && attempt++<item_count+35 && visited<64) {
        if(visited>=3 && GetTickCount64()-stamp>=4)break;
        i=item_count;
        if(priority<2 && equipment.status) {
            for(k=0;k<item_count;k++)if(items[k].handle==equipment.selected[priority] && !items[k].invalid){i=k;break;}
        } else if(priority>=3 && priority<3+claim_count) {
            for(k=0;k<item_count;k++)if(items[k].id==claims[priority-3].creation_id){i=k;break;}
        } else {if(next_phase_item>=item_count)next_phase_item=0;i=next_phase_item++;}
        priority++;if(i>=item_count || phase_visited[i])continue;
        tracked_creation *v=items+i;if(v->invalid || !v->added)continue;
        phase_visited[i]=1;visited++;
        if(!source.installed || !source.tracking || capacity_lost){invalidate(v,NR_CREATION_SOURCE_LOST);continue;}
        int busy=0;
        if(admitted && equipment.status && !check_current(v,&busy) && !busy && !recontextualize_current(v,&busy) && !busy){
            invalidate(v,NR_CREATION_CHANGED);continue;
        }
        /* Busy inventory is not proof of deletion. Revoke freshness until checked again. */
        if(!admitted || !equipment.status || busy) {
            v->checked_ms=0;
            for(j=first;j<=sequence;j++)if(receipts[(j-1)%256].creation_id==v->id){receipts[(j-1)%256].state=0;receipts[(j-1)%256].mapped=0;receipts[(j-1)%256].reason=NR_CREATION_UNADMITTED;quality_records[(j-1)%256].checked_ms=0;}
            continue;
        }
        v->checked_ms=stamp;
        (void)nr_provider_quality(v->definition,&item_quality[i]);
        (void)nr_provider_weapon_metadata(v->definition,v->source_custom_id,&item_metadata[i]);
        for(k=0;k<claim_count;k++)if(claims[k].creation_id==v->id && claims[k].epoch==epoch && claims[k].process_started==started && claims[k].native_version==v->version) {
            nr_creation_claim *q=claims+k;
            if((!v->key || (v->key==q->domain_key && !memcmp(v->uuid,q->domain_uuid,40))) && q->expected_revision==v->revision && q->domain_revision>=v->revision) {
                v->key=q->domain_key;v->revision=q->domain_revision;v->bound_version=v->version;memcpy(v->uuid,q->domain_uuid,40);
            }else rejected++;
        }
        for(j=first;j<=sequence;j++)if(receipts[(j-1)%256].creation_id==v->id) {
            nr_creation_receipt *r=&receipts[(j-1)%256];r->state=1;r->reason=0;r->checked_ms=stamp;r->current_version=v->version;
            r->mapped=(uint32_t)(v->key && v->revision && v->bound_version==v->version);r->domain_key=v->key;r->domain_revision=v->revision;memcpy(r->domain_uuid,v->uuid,40);
            {
                nr_creation_quality_record *q=&quality_records[(j-1)%256];q->sequence=j;q->creation_id=v->id;q->native_version=r->native_version;q->checked_ms=stamp;
                (void)nr_provider_quality(r->definition,&q->after);
                if(r->kind==2)(void)nr_provider_quality(r->before_definition,&q->before);
            }
        }
    }
    for(k=0;k<claim_count;k++)for(i=0;i<item_count;i++)if(items[i].id==claims[k].creation_id) {
        if(!phase_visited[i] && !items[i].invalid && items[i].version==claims[k].native_version)claims[remaining++]=claims[k];break;
    }
    claim_count=remaining;ReleaseSRWLockExclusive(&lock);
    inventory_observation_phase();
#ifndef NR_NO_EQUIPMENT_CENSUS
    nr_existing_equipment_phase();
#endif
}
static int uuid_valid(const char *s) {
    uint32_t i;for(i=0;i<36;i++) {
        if(i==8 || i==13 || i==18 || i==23){if(s[i]!='-')return 0;}
        else if(!((s[i]>='0' && s[i]<='9') || (s[i]>='a' && s[i]<='f')))return 0;
    }
    return !s[36] && !s[37] && !s[38] && !s[39];
}
NR_API int nr_creation_agree(const nr_creation_claim *q) {
    uint32_t i;int result=NR_STALE;
    if(!q || !q->creation_id || !q->native_version || !q->domain_key || !q->domain_revision || !uuid_valid(q->domain_uuid))return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&lock);
    if(q->epoch!=epoch || q->process_started!=started)goto done;
    for(i=0;i<item_count;i++)if(items[i].id==q->creation_id && items[i].added && !items[i].invalid && items[i].version==q->native_version) {
        uint32_t j;
        if(!image || !items[i].checked_ms || GetTickCount64()-items[i].checked_ms>=2500)goto done;
        for(j=0;j<item_count;j++)if((items[j].key==q->domain_key || !memcmp(items[j].uuid,q->domain_uuid,40)) && items+j!=items+i){result=NR_UNSUPPORTED;goto done;}
        if(items[i].key && (items[i].key!=q->domain_key || memcmp(items[i].uuid,q->domain_uuid,40) || q->domain_revision<items[i].revision)){result=NR_UNSUPPORTED;goto done;}
        if(q->expected_revision!=items[i].revision)goto done;
        for(j=0;j<claim_count;j++)if(claims[j].creation_id==q->creation_id || claims[j].domain_key==q->domain_key || !memcmp(claims[j].domain_uuid,q->domain_uuid,40)) {
            result=!memcmp(claims+j,q,sizeof(*q))?NR_PENDING:NR_STALE;goto done;
        }
        if(claim_count==32){result=NR_FULL;goto done;}
        claims[claim_count++]=*q;result=NR_PENDING;break;
    }
done:ReleaseSRWLockExclusive(&lock);return result;
}
NR_API int nr_creation_read(uint64_t after,nr_creation_packet *out) {
    uint64_t first,i;nr_capture_status source;if(!out)return NR_UNSUPPORTED;
    (void)nr_hook_capture_status(&source);memset(out,0,sizeof(*out));
    AcquireSRWLockShared(&lock);out->abi=1;out->record_size=sizeof(nr_creation_receipt);out->source_active=(uint32_t)(image && source.installed && source.tracking);
    out->epoch=epoch;out->process_started=started;out->uptime_ms=GetTickCount64();out->phase_calls=phase_calls;
    first=sequence>256?sequence-255:1;if(first<=retired_through)first=retired_through+1;out->first_sequence=first;out->last_sequence=sequence;out->rejected=rejected;out->capacity_lost=capacity_lost;out->pending_claims=claim_count;
    if(after>=first){if(after==UINT64_MAX)goto done;first=after+1;}
    for(i=first;i<=sequence && out->count<NR_CREATION_PAGE;i++)out->records[out->count++]=receipts[(i-1)%256];
done:ReleaseSRWLockShared(&lock);return NR_APPLIED;
}
NR_API int nr_creation_sources_read(uint64_t after,nr_creation_sources_packet *out) {
    uint64_t first,i;if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));
    (void)nr_provider_sources_read(&out->source);
    out->read_ms=GetTickCount64();
    AcquireSRWLockShared(&lock);out->epoch=epoch;first=sequence>256?sequence-255:1;if(first<=retired_through)first=retired_through+1;
    out->first_sequence=first;out->last_sequence=sequence;
    if(after>=first){if(after==UINT64_MAX)goto done;first=after+1;}
    for(i=first;i<=sequence && out->count<NR_CREATION_PAGE;i++) {
        nr_creation_quality_record *q=&out->records[out->count++];*q=quality_records[(i-1)%256];
        q->sequence=i;q->creation_id=receipts[(i-1)%256].creation_id;q->native_version=receipts[(i-1)%256].native_version;
        if(receipts[(i-1)%256].state!=NR_CREATION_CURRENT)q->checked_ms=0;
    }
done:ReleaseSRWLockShared(&lock);return NR_APPLIED;
}

void nr_creation_prepare_scope(uint64_t call_id) {
    AcquireSRWLockExclusive(&lock);scope_entries[call_id%64].call_id=call_id;scope_entries[call_id%64].sequence=sequence;ReleaseSRWLockExclusive(&lock);
}
void nr_creation_new_run(uint64_t call_id) {
    uint32_t i;AcquireSRWLockExclusive(&lock);
    if(scope_entries[call_id%64].call_id!=call_id){capacity_lost++;loss_call_id=call_id;goto done;}
    reset_transfer_history();
    fresh_call_id=call_id;retired_through=scope_entries[call_id%64].sequence;fresh_floor=retired_through+1;
    if(loss_call_id<call_id)capacity_lost=0;
    for(i=0;i<item_count;i++)if(items[i].id<call_id || (items[i].id & EXPEDITION_PICKUP_ID))invalidate(items+i,NR_CREATION_CHANGED);
done:ReleaseSRWLockExclusive(&lock);
}
NR_API int nr_creation_stream_read(nr_creation_stream *out) {
    uint32_t i;if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));AcquireSRWLockShared(&lock);
    out->abi=1;out->item_capacity=NR_CREATION_ITEMS;out->history_capacity=256;out->process_started=started;out->epoch=epoch;
    out->first_sequence=sequence>256?sequence-255:1;if(out->first_sequence<=retired_through)out->first_sequence=retired_through+1;
    out->last_sequence=sequence;out->acknowledged=acknowledged;out->retired_through=retired_through;out->fresh_call_id=fresh_call_id;out->fresh_floor=fresh_floor;out->capacity_lost=capacity_lost;
    for(i=0;i<item_count;i++)if(!items[i].invalid)out->active_items++;
    ReleaseSRWLockShared(&lock);return NR_APPLIED;
}
NR_API int nr_creation_acknowledge(const nr_creation_ack *ack) {
    int result=NR_STALE;if(!ack)return NR_UNSUPPORTED;AcquireSRWLockExclusive(&lock);
    if(ack->process_started!=started || ack->epoch!=epoch || ack->consumed>sequence || ack->consumed<acknowledged)goto done;
    if(ack->consumed==acknowledged){result=NR_ALREADY_APPLIED;goto done;}
    if(ack->expected_ack!=acknowledged)goto done;
    acknowledged=ack->consumed;result=NR_APPLIED;
done:ReleaseSRWLockExclusive(&lock);return result;
}
int nr_creation_attachment_committed(uint64_t actor,uint64_t key,uint64_t revision,
    uint32_t handle,uint32_t definition,const int32_t before[3],const int32_t after[3]) {
    uint32_t i;int result=NR_STALE;tracked_creation candidate;
    if(!before || !after || !key || !revision || !nr_admitted_thread())return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&lock);
    for(i=0;i<item_count;i++) {
        tracked_creation *v=items+i;
        if(v->invalid || !v->added || v->key!=key || v->revision!=revision || v->bound_version!=v->version ||
           v->handle!=handle || v->definition!=definition || v->context[4]!=actor)continue;
        if(memcmp(v->attachments,before,12))break;
        candidate=*v;memcpy(candidate.attachments,after,12);
        if(!current(&candidate))break;
        memcpy(v->attachments,after,12);v->checked_ms=GetTickCount64();result=NR_APPLIED;break;
    }
    ReleaseSRWLockExclusive(&lock);return result;
}

int nr_creation_key_retained(uint64_t domain_key) {
    uint32_t i;int result=NR_STALE;
    if(!domain_key || !nr_scheduler_on_observed_phase())return NR_UNSUPPORTED;
    AcquireSRWLockShared(&lock);
    if(!image || capacity_lost)result=NR_UNSUPPORTED;
    else for(i=0;i<item_count;i++)if(items[i].key==domain_key && items[i].added && !items[i].invalid){result=NR_APPLIED;break;}
    ReleaseSRWLockShared(&lock);return result;
}
NR_API int nr_creation_items_read(uint32_t after_index,nr_current_items *out) {
    uint32_t i;if(!out || after_index>NR_CREATION_ITEMS)return NR_UNSUPPORTED;
    memset(out,0,sizeof(*out));out->abi=2;out->read_ms=GetTickCount64();AcquireSRWLockShared(&lock);
    out->process_started=started;out->epoch=epoch;
    for(i=after_index;i<item_count && out->count<8;i++) {
        tracked_creation *v=items+i;nr_current_item *entry;nr_creation_receipt *r;
        if(!v->added || v->invalid)continue;
        entry=&out->items[out->count++];r=&entry->receipt;r->sequence=v->last_sequence;r->creation_id=v->id;r->native_version=r->current_version=v->version;
        r->checked_ms=v->checked_ms;r->address=v->address;r->actor=v->context[4];r->handle=v->handle;r->definition=v->definition;
        r->domain_key=v->key;r->domain_revision=v->revision;memcpy(r->domain_uuid,v->uuid,40);memcpy(r->attachments,v->attachments,12);
        r->state=v->checked_ms && out->read_ms-v->checked_ms<2500?1U:0U;r->reason=r->state?0U:NR_CREATION_UNADMITTED;
        r->mapped=(uint32_t)(v->key && v->revision && v->bound_version==v->version);entry->quality=item_quality[i];entry->metadata=item_metadata[i];
        entry->override_skill=v->skill_id;memcpy(entry->spells,v->spells,sizeof(entry->spells));
    }
    out->next_index=i;out->done=(uint32_t)(i>=item_count);ReleaseSRWLockShared(&lock);return NR_APPLIED;
}
NR_API int nr_creation_skill_read(const nr_creation_skill_query *q,int32_t *override_skill) {
    uint32_t i;uint64_t now=GetTickCount64();int result=NR_STALE;
    if(!q || !override_skill || !q->creation_id || !q->native_version)return NR_UNSUPPORTED;
    AcquireSRWLockShared(&lock);
    if(!image || capacity_lost || q->process_started!=started || q->epoch!=epoch)goto done;
    for(i=0;i<item_count;i++) {
        const tracked_creation *v=items+i;
        if(v->id!=q->creation_id)continue;
        if(!v->added || v->invalid || v->version!=q->native_version || v->handle!=q->handle ||
           v->definition!=q->definition || !v->checked_ms || now-v->checked_ms>=2500 || !current(v))break;
        *override_skill=v->skill_id;result=NR_APPLIED;break;
    }
done:ReleaseSRWLockShared(&lock);return result;
}
int nr_creation_marker_items(uint64_t actor,const uint32_t handles[6],nr_marker_item out[6],uint64_t *creation_epoch) {
    uint32_t slot,i;int result=NR_APPLIED;
    if(!actor || !handles || !out || !creation_epoch)return NR_UNSUPPORTED;
    memset(out,0,sizeof(nr_marker_item)*6);AcquireSRWLockShared(&lock);*creation_epoch=epoch;
    for(slot=0;slot<6;slot++) {
        nr_marker_item *item=out+slot;item->handle=handles[slot];if(handles[slot]==UINT32_MAX)continue;
        for(i=0;i<item_count;i++)if(items[i].handle==handles[slot] && items[i].context[4]==actor && items[i].added && !items[i].invalid)break;
        if(i==item_count) {
            tracked_creation candidate={0};uint64_t ptr=0;unsigned char raw[0x108];
            candidate.handle=handles[slot];
            if((candidate.handle&0xf0000000)!=0x80000000 || (candidate.handle&0xffff)>=4096 ||
               !copy(candidate.context,(uint64_t)(uintptr_t)image+0x3c078d0,8) ||
               !copy(candidate.context+1,candidate.context[0]+8,8) ||
               !copy(candidate.context+3,(uint64_t)(uintptr_t)image+0x3c0f0a8,8) ||
               !copy(candidate.context+4,candidate.context[3]+0x174e8,8) || candidate.context[4]!=actor ||
               !copy(candidate.context+5,(uint64_t)(uintptr_t)image+0x3c131c8,8) ||
               !copy(&ptr,candidate.context[5]+8+(size_t)(candidate.handle&0xffff)*8,8) || !copy(raw,ptr,sizeof(raw))) {result=NR_UNSUPPORTED;continue;}
            candidate.context[2]=candidate.context[1]+0x1d8;candidate.address=ptr;candidate.definition=word(raw+12);
            candidate.skill_id=(int32_t)word(raw+0x1c);candidate.source_custom_id=(int32_t)word(raw+0x44);memcpy(candidate.attachments,raw+32,12);
            if(!current(&candidate)){result=NR_UNSUPPORTED;continue;}
            item->definition=candidate.definition;item->custom_id=candidate.source_custom_id;
            memcpy(item->attachments,candidate.attachments,12);continue;
        }
        if(!current(items+i)){result=NR_UNSUPPORTED;continue;}
        {
            const tracked_creation *v=items+i;
            item->creation_id=v->id;item->native_version=v->version;item->domain_key=v->key;item->domain_revision=v->revision;
            item->definition=v->definition;item->custom_id=v->source_custom_id;
            memcpy(item->attachments,v->attachments,12);memcpy(item->domain_uuid,v->uuid,40);
        }
    }
    ReleaseSRWLockShared(&lock);return result;
}
int nr_creation_rebuilt_actor_evidence(uint64_t actor) {
    nr_actor_source actual;uint32_t i;int result=NR_STALE;
    if(!nr_scheduler_on_observed_phase())return result;nr_provider_actor_read(&actual);
    if(!actual.status || actual.actor!=actor)return result;
    AcquireSRWLockShared(&lock);
    if(!capacity_lost)for(i=0;i<item_count;i++) {
        const tracked_creation *v=items+i;
        if(!v->invalid && v->added && v->key && v->revision && v->bound_version==v->version && v->last_sequence<=acknowledged &&
           v->context[4]==actor && current(v)){result=NR_APPLIED;break;}
    }
    ReleaseSRWLockShared(&lock);return result;
}
#include "transfer_admission.inc"
#include "inventory_observation.inc"
