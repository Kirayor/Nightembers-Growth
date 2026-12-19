/* Only retire the execution cache. The creation book and personal stacks survive. */
static int discard_binding(uint32_t index) {
    if(working.items[index].key) {
        int status=nr_live_host_forget_item(actor.key,actor.epoch,working.items[index].key);
        if(status!=NR_APPLIED && status!=NR_ALREADY_APPLIED)return 0;
    }
    working.item_count--;
    memmove(working.items+index,working.items+index+1,(working.item_count-index)*sizeof(working.items[0]));
    memset(working.items+working.item_count,0,sizeof(working.items[0]));
    return 1;
}
static int refresh_items(uint64_t current_actor,uint32_t proofs) {
    uint32_t i,j;int result;
    for(i=0;i<working.item_count;) {
        result=working.items[i].key?nr_creation_key_retained(working.items[i].key):NR_STALE;
        if(result==NR_APPLIED){i++;continue;}
        if(result!=NR_STALE || !discard_binding(i))return 0;
    }
    /* Reserve only after cache and host both succeed. Retry rejected items next scan. */
    for(j=0;j<8;j++) {
        if(nr_creation_items_read(cursor,&page)!=NR_APPLIED)return 0;
        for(i=0;i<page.count;i++) {
            const nr_creation_receipt *rec=&page.items[i].receipt;nr_item_binding item={0};nr_production_item *saved=NULL;
            int adding;
            if(!rec->domain_key)continue;
            for(uint32_t k=0;k<working.item_count;k++)if(working.items[k].key==rec->domain_key){saved=working.items+k;break;}
            adding=saved==NULL;
            if(saved)saved->identity_cache=0;
            if(!rec->mapped || rec->state!=NR_CREATION_CURRENT || rec->actor!=current_actor || GetTickCount64()-rec->checked_ms>=2500)continue;
            if(adding){
                if(working.item_count>=NR_SLOTS_PER_ACTOR)continue;
                saved=working.items+working.item_count;
                memset(saved,0,sizeof(*saved));
            }
            item.key=rec->domain_key;item.revision=rec->domain_revision;item.item=(void*)(uintptr_t)rec->address;item.handle=rec->handle;item.definition=rec->definition;
            {int cache_status;nr_attachment_cache_result native_cache;
             cache_status=nr_native_ordinary_enabled()?nr_native_ordinary_cache(&actor,item.item,item.handle,item.definition,rec->attachments,&native_cache):
                 nr_attachment_identity_cache(&actor,item.item,item.handle,item.definition,rec->attachments);
             if(cache_status!=NR_APPLIED) continue;}
            if(saved->revision!=item.revision || saved->handle!=item.handle || saved->definition!=item.definition) {
                result=nr_live_host_bind_item(actor.key,actor.epoch,&item,proofs);
                if(result!=NR_APPLIED && result!=NR_ALREADY_APPLIED)continue;
            }
            if(adding)working.item_count++;
            saved->key=item.key;saved->revision=item.revision;saved->checked_ms=GetTickCount64();saved->native_version=rec->native_version;
            saved->handle=item.handle;saved->definition=item.definition;saved->identity_cache=1;memcpy(saved->attachments,rec->attachments,12);
        }
        cursor=page.next_index;if(page.done){cursor=0;break;}
    }
    for(i=0;i<working.item_count;) {
        if(working.items[i].identity_cache && GetTickCount64()-working.items[i].checked_ms<2500){i++;continue;}
        if(!discard_binding(i))return 0;
    }
    if(working.item_count)return 1;
#ifdef NE_DUAL_BASELINE
    /* An empty loadout can still have actor effects awaiting removal.
     * The caller already checked the session, scheduler and actor. Verify
     * all six handles before allowing the empty cache through. No weapon
     * binding is fabricated and a failed cache scan still returns above. */
    nr_equipment_source empty={0};
    if(nr_provider_equipment_read(&empty)!=NR_APPLIED || !empty.status ||
       empty.actor!=current_actor || empty.actor_epoch!=actor.epoch ||
       !empty.hp_status || empty.hp<=0 || GetTickCount64()-empty.read_ms>1000)return 0;
    for(i=0;i<6;i++)if(empty.handles[i]!=UINT32_MAX)return 0;
    return 1;
#else
    return 0;
#endif
}
