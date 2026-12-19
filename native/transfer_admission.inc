/* UID provenance is supplied only by the synchronous native transfer observer.
 * These functions move journal ownership after actual inventory absence and
 * acceptance; they never alter a native item or infer identity from its name. */
static int transfer_absent(const tracked_creation *v) {
    uint64_t c[6]={0},again[6]={0},array,address;unsigned char header[80],check[80],entry[20],entry_check[20];
    uint32_t primary,alternate,i,status;
    if(!copy(c,(uint64_t)(uintptr_t)image+0x3c078d0,8) || !copy(c+1,c[0]+8,8) || !c[1] ||
       !copy(c+3,(uint64_t)(uintptr_t)image+0x3c0f0a8,8) || !copy(c+4,c[3]+0x174e8,8) ||
       !copy(c+5,(uint64_t)(uintptr_t)image+0x3c131c8,8))return NR_UNSUPPORTED;
    c[2]=c[1]+0x1d8;if(memcmp(c,v->context,48) || !copy(header,c[2]+0x1c8,80) || !copy(&status,c[2]+0x304,4) || status)return NR_UNSUPPORTED;
    primary=word(header+0x1c);alternate=word(header+0xc);if(primary>4096 || alternate>4096 || primary+alternate>4096)return NR_UNSUPPORTED;
    for(i=0;i<primary+alternate;i++) {
        array=wide(header+(i<primary?0x40:0x30));address=array+(size_t)(i<primary?i:i-primary)*20;
        if(!copy(entry,address,20) || !copy(entry_check,address,20) || memcmp(entry,entry_check,20))return NR_UNSUPPORTED;
        if(word(entry)==v->handle)return NR_STALE;
    }
    if(!copy(check,c[2]+0x1c8,80) || memcmp(header,check,80) || !copy(&status,c[2]+0x304,4) || status ||
       !copy(again,(uint64_t)(uintptr_t)image+0x3c078d0,8) || !copy(again+1,again[0]+8,8) ||
       !copy(again+3,(uint64_t)(uintptr_t)image+0x3c0f0a8,8) || !copy(again+4,again[3]+0x174e8,8) ||
       !copy(again+5,(uint64_t)(uintptr_t)image+0x3c131c8,8))return NR_UNSUPPORTED;
    again[2]=again[1]+0x1d8;return memcmp(c,again,48)?NR_STALE:NR_APPLIED;
}
static tracked_creation *transfer_old(const nr_marker_item *old_item) {
    uint32_t i;if(!old_item || !old_item->domain_key || !old_item->domain_revision)return NULL;
    for(i=0;i<item_count;i++)if(items[i].id==old_item->creation_id && items[i].handle==old_item->handle &&
        items[i].version==old_item->native_version && items[i].key==old_item->domain_key && items[i].revision==old_item->domain_revision &&
        !memcmp(items[i].uuid,old_item->domain_uuid,40))return items+i;
    return NULL;
}
int nr_creation_transfer_absent(const nr_marker_item *old_item) {
    tracked_creation *v;int result=NR_STALE;
    if(!nr_scheduler_on_observed_phase() || !nr_admitted_thread())return NR_UNSUPPORTED;
    AcquireSRWLockShared(&lock);v=transfer_old(old_item);if(v)result=transfer_absent(v);ReleaseSRWLockShared(&lock);return result;
}
int nr_creation_transfer_admit(const nr_marker_item *old_item,uint32_t new_handle,uint64_t occurred_ms,nr_marker_item *out,uint64_t *source_epoch) {
    tracked_creation *old,*v=NULL,candidate;nr_lineage_record receipt={0};unsigned char raw[0x108];uint32_t i,index=0,remaining=0;int result=NR_STALE;
    nr_weapon_quality quality;nr_weapon_metadata metadata;
    if(!out || !source_epoch || !occurred_ms || new_handle==UINT32_MAX || !nr_scheduler_on_observed_phase() || !nr_admitted_thread())return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&lock);old=transfer_old(old_item);
    if(!old || transfer_absent(old)!=NR_APPLIED)goto done;
    for(i=0;i<item_count;i++)if(items[i].handle==new_handle && !items[i].invalid){v=items+i;index=i;break;}
    if(!v || v==old || v->added || v->key || memcmp(v->context,old->context,48) || !copy(raw,v->address,sizeof(raw)))goto done;
    candidate=*v;candidate.definition=word(raw+12);candidate.skill_id=(int32_t)word(raw+0x1c);candidate.source_custom_id=(int32_t)word(raw+0x44);memcpy(candidate.attachments,raw+32,12);
    if(candidate.definition!=old_item->definition || memcmp(candidate.attachments,old_item->attachments,12) ||
       candidate.source_custom_id!=old_item->custom_id || !current(&candidate))goto done;
    if(nr_provider_quality(candidate.definition,&quality)!=NR_APPLIED || !quality.status ||
       nr_provider_weapon_metadata(candidate.definition,candidate.source_custom_id,&metadata)!=NR_APPLIED || !metadata.status)goto done;
    if(sequence-(acknowledged>retired_through?acknowledged:retired_through)>=256){result=NR_FULL;goto done;}
    candidate.added=1;candidate.version=1;candidate.key=old->key;candidate.revision=old->revision;candidate.bound_version=1;candidate.checked_ms=GetTickCount64();memcpy(candidate.uuid,old->uuid,40);
    invalidate(old,NR_CREATION_CHANGED);old->key=old->revision=old->bound_version=0;memset(old->uuid,0,40);
    for(i=0;i<claim_count;i++)if(claims[i].creation_id!=old_item->creation_id && claims[i].domain_key!=candidate.key)claims[remaining++]=claims[i];claim_count=remaining;
    *v=candidate;item_quality[index]=quality;item_metadata[index]=metadata;
    receipt.call_id=v->id;receipt.return_ms=occurred_ms;emit(v,&receipt,1,UINT32_MAX);
    memset(out,0,sizeof(*out));out->creation_id=v->id;out->native_version=v->version;out->domain_key=v->key;out->domain_revision=v->revision;
    out->handle=v->handle;out->definition=v->definition;out->custom_id=metadata.custom_status?metadata.custom_id:v->source_custom_id;
    memcpy(out->attachments,v->attachments,12);memcpy(out->domain_uuid,v->uuid,40);*source_epoch=epoch;result=NR_APPLIED;
done:ReleaseSRWLockExclusive(&lock);return result;
}
