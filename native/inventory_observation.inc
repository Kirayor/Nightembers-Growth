/* Included after creation tracker helpers. These are process-local
 * ownership observations and never claim saved-game identity. */
typedef struct inventory_view {
    nr_inventory_observation_packet header;
    nr_inventory_observed_item items[NR_INVENTORY_OBSERVATION_LIMIT];
} inventory_view;
static SRWLOCK inventory_lock=SRWLOCK_INIT;
static inventory_view inventory_latest,inventory_export,inventory_work;
static unsigned char inventory_entries[4096][20];
static uint64_t inventory_generation;
#include "transfer_recent.inc"
static void reset_transfer_history(void) {
    AcquireSRWLockExclusive(&inventory_lock);
    memset(recent_transfers,0,sizeof(recent_transfers));
    ReleaseSRWLockExclusive(&inventory_lock);
}
/* Use the confirmed local inventory for growth pickups that missed the
 * factory/add receipt path. The handle includes the native slot generation. */
extern int nr_seed_starting_shield(uint64_t actor_ptr,uint64_t actor_epoch,uint64_t run_id,void *item,uint32_t handle);
extern int nr_first_inventory(unsigned char *item,const unsigned char *snapshot);
static void register_expedition_pickups(inventory_view *view,const uint64_t context[6],uint32_t verified) {
    static uint32_t seen[4096];
    static uint64_t scope_epoch,run,manager,serial,seed_epoch,seed_run;
    const nr_inventory_observed_item *starter=NULL;
    uint64_t starter_run=0,starter_epoch=0;
    nr_lifecycle_packet life;
    uint32_t i;

    if(!verified)return;
    nr_lifecycle_read(UINT64_MAX,&life);
    if(!life.current_readable || !life.source_enabled || !life.tracking || life.source_lost ||
       life.current_mode!=2 || life.steam_id!=view->header.steam_id ||
       life.process_started!=view->header.process_started)return;

    AcquireSRWLockExclusive(&lock);
    if(!fresh_call_id || epoch!=view->header.creation_epoch)goto done;
    if(scope_epoch!=epoch || run!=fresh_call_id || manager!=context[5]) {
        memset(seen,0,sizeof(seen));
        scope_epoch=epoch;run=fresh_call_id;manager=context[5];
    }
    for(i=0;i<verified;i++) {
        nr_inventory_observed_item *entry=view->items+i;
        uint32_t handle=entry->identity.handle,index=handle&0xffffU;
        int32_t positive=entry->identity.attachments[0];
        nr_lineage_record receipt={0};
        tracked_creation *v;
        int transferring;

        /* Starting equipment bypasses the loot descriptor. Seed the real slot
         * once on the local game phase; the next validated census registers it. */
        if(!starter && positive==-1 && entry->identity.definition==30750000 &&
           (seed_epoch!=epoch || seed_run!=fresh_call_id) &&
           entry->identity.attachments[1]==-1 && entry->identity.attachments[2]==-1 &&
           ((int32_t)word(entry->native_item+0x1c)==-1 || word(entry->native_item+0x1c)==303) && index<4096 &&
           !find(handle,entry->address) && !nr_transfer_pending_handle(handle)) {
            nr_equipment_source gear={0};
            if(nr_provider_equipment_at_event(&gear)==NR_APPLIED &&
               gear.actor==context[4] && gear.actor_epoch==view->header.actor_epoch &&
               (gear.handles[0]==handle || gear.handles[3]==handle) &&
               nr_provider_starter_parry_blessing()) {
                starter=entry;starter_epoch=epoch;starter_run=fresh_call_id;
            }
        }
        if(index>=4096 || seen[index]==handle)continue;
        /* Verified local census for arrivals without a placement or add event.
         * The consumed recipe, not the slot number, prevents another roll. */
        if(entry->identity.custom_id>=94500000 && entry->identity.custom_id<94800000 &&
           !entry->identity.creation_id && !nr_transfer_pending_handle(handle)) {
            /* A factory record can predate a missed add. Never change an
             * already admitted item, or one belonging to a different actor. */
            v=find(handle,entry->address);
            if(v && (v->added || v->definition!=entry->identity.definition ||
                     memcmp(v->context,context,sizeof(v->context))))continue;
            unsigned char *item=(unsigned char*)(uintptr_t)entry->address;
            if(nr_first_inventory(item,entry->native_item)) {
                memcpy(entry->native_item+0x20,item+0x20,12);
                memcpy(entry->native_item+0x44,item+0x44,4);
                entry->identity.custom_id=(int32_t)word(item+0x44);
                memcpy(entry->identity.attachments,item+0x20,12);
                positive=entry->identity.attachments[0];
            }
        }
        if(positive<9801000 || positive>9801215)continue;
        v=find(handle,entry->address);
        if(v && v->added){seen[index]=handle;continue;}
        transferring=nr_transfer_pending_handle(handle);
        if(!v) {
            v=creation_slot();
            if(!v)continue;
            memset(v,0,sizeof(*v));
            v->id=EXPEDITION_PICKUP_ID+(++serial);
            v->address=entry->address;
            v->handle=handle;
            v->definition=entry->identity.definition;
            memcpy(v->context,context,sizeof(v->context));
        }
        /* A pending handoff keeps its own UID-verified admission path. */
        if(transferring)continue;
        if(memcmp(v->context,context,sizeof(v->context)) || v->definition!=entry->identity.definition)continue;
        if(sequence-(acknowledged>retired_through?acknowledged:retired_through)>=256)continue;
        v->added=1;v->version=1;
        v->skill_id=(int32_t)word(entry->native_item+0x1c);
        memcpy(v->spells,entry->native_item+0x2c,sizeof(v->spells));
        v->source_custom_id=entry->identity.custom_id;
        memcpy(v->attachments,entry->identity.attachments,sizeof(v->attachments));
        receipt.call_id=fresh_call_id;
        receipt.return_ms=view->header.read_ms;
        emit(v,&receipt,1,UINT32_MAX);
        seen[index]=handle;
    }
done:
    ReleaseSRWLockExclusive(&lock);
    /* Native item update can emit observations. Never hold the creation lock across it. */
    if(starter && nr_seed_starting_shield(context[4],view->header.actor_epoch,starter_run,
            (void*)(uintptr_t)starter->address,starter->identity.handle)==NR_PENDING){
        seed_epoch=starter_epoch;seed_run=starter_run;
    }
}
/* Only individually stable items may be registered. Never expose a partial
 * list as a complete inventory: omissions must not be interpreted as drops. */
static uint32_t recheck_items(inventory_view *out,const uint64_t c[6],uint32_t count,int *incomplete) {
    uint32_t i,verified=0;
    for(i=0;i<count;i++){
        nr_inventory_observed_item *v=out->items+i;
        uint64_t ptr;
        unsigned char raw[sizeof(v->native_item)];
        if(!v->address || !copy(&ptr,c[5]+8+(size_t)(v->identity.handle&0xffff)*8,8) ||
           ptr!=v->address || !copy(raw,ptr,sizeof(raw)) || memcmp(raw,v->native_item,sizeof(raw))){
            *incomplete=1;
            continue;
        }
        if(verified!=i)out->items[verified]=*v;
        verified++;
    }
    return verified;
}
static void finish_inventory_pass(inventory_view *out,const uint64_t c[6],uint32_t verified,int incomplete) {
    register_expedition_pickups(out,c,verified);
    if(!incomplete){
        out->header.valid=1;out->header.reason=0;out->header.total=verified;
    }
}
static void inventory_observation_phase(void) {
    inventory_view *out=&inventory_work;nr_actor_source actor,again;nr_provider_sources source;nr_capture_status capture;
    uint64_t c[6]={0},later[6]={0},array,ptr;unsigned char header[80],check[80];
    int incomplete=0;
    uint32_t status,primary,alternate,i,j,count=0;
    memset(out,0,sizeof(*out));out->header.abi=1;out->header.reason=1;
    out->header.process_started=started;out->header.creation_epoch=epoch;out->header.read_ms=GetTickCount64();
    nr_provider_sources_read(&source);nr_provider_actor_read(&actor);nr_hook_capture_status(&capture);
    out->header.steam_id=source.steam_id;out->header.actor=actor.actor;out->header.actor_epoch=actor.epoch;
    if(!image || !nr_scheduler_on_observed_phase() || !source.profile_valid || !source.phase_current || !source.account_status ||
       !actor.status || source.actor!=actor.actor || !capture.installed || !capture.tracking || nr_provider_account_now()!=source.steam_id)goto done;
    out->header.reason=2;
    if(!copy(c,(uint64_t)(uintptr_t)image+0x3c078d0,8) || !copy(c+1,c[0]+8,8) ||
       !copy(c+3,(uint64_t)(uintptr_t)image+0x3c0f0a8,8) || !copy(c+4,c[3]+0x174e8,8) || c[4]!=actor.actor ||
       !copy(c+5,(uint64_t)(uintptr_t)image+0x3c131c8,8))goto done;
    c[2]=c[1]+0x1d8;out->header.item_manager=c[5];out->header.local_inventory=c[2];
    if(!copy(header,c[2]+0x1c8,80) || !copy(&status,c[2]+0x304,4) || status)goto done;
    primary=word(header+0x1c);alternate=word(header+0xc);
    if(primary>4096 || alternate>4096 || primary+alternate>4096)goto done;
    out->header.reason=3;
    for(i=0;i<primary+alternate;i++) {
        uint32_t handle,definition;nr_inventory_observed_item *v;
        array=wide(header+(i<primary?0x40:0x30));
        if(!copy(inventory_entries[i],array+(size_t)(i<primary?i:i-primary)*20,20))goto done;
        handle=word(inventory_entries[i]);definition=word(inventory_entries[i]+4);
        if(handle==UINT32_MAX || (handle&0xf0000000)!=0x80000000)continue;
        if(count==NR_INVENTORY_OBSERVATION_LIMIT){out->header.reason=4;goto done;}
        for(j=0;j<count;j++)if(out->items[j].identity.handle==handle)break;
        if(j<count){out->items[j].address=0;incomplete=1;continue;}
        if((handle&0xffff)>=4096 || word(inventory_entries[i]+8)!=1){incomplete=1;continue;}
        v=out->items+count;
        if(!copy(&ptr,c[5]+8+(size_t)(handle&0xffff)*8,8) || !copy(v->native_item,ptr,sizeof(v->native_item)) ||
           wide(v->native_item)!=(uint64_t)(uintptr_t)image+0x2c32488 || word(v->native_item+8)!=handle || word(v->native_item+12)!=definition){incomplete=1;continue;}
        v->address=ptr;memcpy(v->inventory_entry,inventory_entries[i],20);v->identity.handle=handle;v->identity.definition=definition;
        v->identity.custom_id=(int32_t)word(v->native_item+0x44);memcpy(v->identity.attachments,v->native_item+0x20,12);
        AcquireSRWLockShared(&lock);
        for(j=0;j<item_count;j++) {
            const tracked_creation *t=items+j;
            if(t->invalid || !t->added || t->context[5]!=c[5] || t->context[4]!=actor.actor || t->handle!=handle || t->address!=ptr ||
               t->definition!=definition || t->skill_id!=(int32_t)word(v->native_item+0x1c) || t->source_custom_id!=(int32_t)word(v->native_item+0x44) || memcmp(t->attachments,v->native_item+0x20,12))continue;
            v->identity.creation_id=t->id;v->identity.native_version=t->version;
            if(!capacity_lost && t->bound_version==t->version){v->identity.domain_key=t->key;v->identity.domain_revision=t->revision;memcpy(v->identity.domain_uuid,t->uuid,40);}
            break;
        }
        ReleaseSRWLockShared(&lock);count++;
    }
    for(i=0;i<primary+alternate;i++) {
        array=wide(header+(i<primary?0x40:0x30));
        if(!copy(check,array+(size_t)(i<primary?i:i-primary)*20,20) || memcmp(check,inventory_entries[i],20))goto done;
    }
    count=recheck_items(out,c,count,&incomplete);
    if(!copy(check,c[2]+0x1c8,80) || memcmp(check,header,80) || !copy(&status,c[2]+0x304,4) || status ||
       !copy(later,(uint64_t)(uintptr_t)image+0x3c078d0,8) || !copy(later+1,later[0]+8,8) ||
       !copy(later+3,(uint64_t)(uintptr_t)image+0x3c0f0a8,8) || !copy(later+4,later[3]+0x174e8,8) ||
       !copy(later+5,(uint64_t)(uintptr_t)image+0x3c131c8,8))goto done;
    later[2]=later[1]+0x1d8;nr_provider_actor_read(&again);
    if(memcmp(c,later,sizeof(c)) || !again.status || again.epoch!=actor.epoch || again.actor!=actor.actor || nr_provider_account_now()!=source.steam_id)goto done;
    finish_inventory_pass(out,c,count,incomplete);
done:
    AcquireSRWLockExclusive(&inventory_lock);
    if(out->header.valid)for(i=0;i<out->header.total;i++)remember_transfer(&out->header,&out->items[i].identity);
    out->header.generation=++inventory_generation;inventory_latest=*out;ReleaseSRWLockExclusive(&inventory_lock);
}
/* The serialize callback may run after the item leaves the inventory list.
 * Match its complete generation-bearing handle to the last verified census. */
int nr_inventory_recent_item(uint64_t actor,uint64_t actor_epoch,uint64_t steam,uint32_t handle,nr_marker_item *out,uint64_t *source_epoch) {
    int found;
    AcquireSRWLockShared(&inventory_lock);
    found=recall_transfer(actor,actor_epoch,steam,handle,GetTickCount64(),out,source_epoch);
    ReleaseSRWLockShared(&inventory_lock);return found;
}
NR_API int nr_inventory_observation_read(const nr_inventory_observation_request *q,nr_inventory_observation_packet *out) {
    uint32_t i;int result=NR_STALE;if(!q || !out || q->reserved || q->after>NR_INVENTORY_OBSERVATION_LIMIT || (!q->generation && q->after))return NR_UNSUPPORTED;
    memset(out,0,sizeof(*out));AcquireSRWLockExclusive(&inventory_lock);
    if(!q->generation)inventory_export=inventory_latest;
    if(!inventory_export.header.generation || q->after>inventory_export.header.total || (q->generation && q->generation!=inventory_export.header.generation))goto done;
    *out=inventory_export.header;
    for(i=q->after;i<out->total && out->count<8;i++)out->items[out->count++]=inventory_export.items[i];
    out->next_index=i;out->done=(uint32_t)(i>=out->total);result=NR_APPLIED;
done:ReleaseSRWLockExclusive(&inventory_lock);return result;
}
