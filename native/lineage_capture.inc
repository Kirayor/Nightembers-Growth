#include "first_drop.inc"
#include "ground_preview.inc"
int nr_first_configure(const wchar_t *root) { return first_configure(root); }
int nr_first_inventory(unsigned char *item,const unsigned char *snapshot) {
    int result=first_materialized(item,snapshot,first_random);
    if(result)nr_transfer_placement_stat(3+result);
    return result;
}
/* Fixed five-site pickup/upgrade capture. Included in native_hook.c to share
 * its retained thread objects, stop/drain and current-process quiescence. */
extern void nr_lineage_entry_0(void),nr_lineage_entry_1(void),nr_lineage_entry_2(void),nr_lineage_entry_3(void),nr_lineage_entry_4(void);
extern void nr_lineage_return_0(void),nr_lineage_return_1(void),nr_lineage_return_2(void),nr_lineage_return_3(void),nr_lineage_return_4(void);
extern void nr_lineage_entry_5(void),nr_lineage_entry_6(void),nr_lineage_return_5(void),nr_lineage_return_6(void);
extern void nr_lineage_entry_7(void),nr_lineage_entry_8(void),nr_lineage_entry_9(void),nr_lineage_entry_10(void);
extern void nr_lineage_return_7(void),nr_lineage_return_8(void),nr_lineage_return_9(void),nr_lineage_return_10(void);
extern void nr_lineage_entry_11(void),nr_lineage_return_11(void);
extern void nr_lineage_entry_12(void),nr_lineage_entry_13(void),nr_lineage_entry_14(void),nr_lineage_entry_15(void),nr_lineage_entry_16(void),nr_lineage_entry_17(void);
extern void nr_lineage_return_12(void),nr_lineage_return_13(void),nr_lineage_return_14(void),nr_lineage_return_15(void),nr_lineage_return_16(void),nr_lineage_return_17(void);
extern void nr_lineage_entry_18(void),nr_lineage_return_18(void);
extern void nr_lineage_entry_19(void),nr_lineage_return_19(void);
void *nr_lineage_trampolines[20],*nr_lineage_return_trampolines[20];
static void (*lineage_entries[20])(void)={nr_lineage_entry_0,nr_lineage_entry_1,nr_lineage_entry_2,nr_lineage_entry_3,nr_lineage_entry_4,nr_lineage_entry_5,nr_lineage_entry_6,nr_lineage_entry_7,nr_lineage_entry_8,nr_lineage_entry_9,nr_lineage_entry_10,nr_lineage_entry_11,nr_lineage_entry_12,nr_lineage_entry_13,nr_lineage_entry_14,nr_lineage_entry_15,nr_lineage_entry_16,nr_lineage_entry_17,nr_lineage_entry_18,nr_lineage_entry_19};
static void (*lineage_returns[20])(void)={nr_lineage_return_0,nr_lineage_return_1,nr_lineage_return_2,nr_lineage_return_3,nr_lineage_return_4,nr_lineage_return_5,nr_lineage_return_6,nr_lineage_return_7,nr_lineage_return_8,nr_lineage_return_9,nr_lineage_return_10,nr_lineage_return_11,nr_lineage_return_12,nr_lineage_return_13,nr_lineage_return_14,nr_lineage_return_15,nr_lineage_return_16,nr_lineage_return_17,nr_lineage_return_18,nr_lineage_return_19};
static const nr_lineage_site *active_lineage_sites=expected_lineage_profile.sites;
static uint32_t active_lineage_count=5,active_observation_kind=0;
static unsigned char *lineage_image;
static nr_lineage_record lineage_ring[1024];
static int lineage_read(void *out,uintptr_t address,size_t size) {
    if(address<0x10000 || address>=0x800000000000ULL || size>0x800000000000ULL-address){memset(out,0,size);return 0;}
    return capture_copy(out,(void*)address,size);
}
static void lineage_item_handle(nr_lineage_item *out,uintptr_t manager,uint32_t handle);
#include "parry_observation.inc"
#include "rescue_observation.inc"
static void lineage_emit_locked(nr_lineage_record *value) {
    if(value->entry.kind==29 && !rescue_changed(value))return;
    if(value->entry.kind==29 || value->entry.kind==30) {
        value->sequence=++lineage_sequence;lineage_ring[(lineage_sequence-1)%1024]=*value;
        if(lineage_sequence>1024)capture_status.dropped++;
        if(value->state==NR_CALL_ABANDONED)capture_status.abandoned++;
        if(value->state==NR_CALL_ORPHAN_RETURN)capture_status.orphaned++;
        if(value->state==NR_CALL_DEPTH_OVERFLOW)capture_status.depth_overflow++;
        return;
    }
    if(value->entry.kind>=23){nr_pickup_observation_return(value);nr_transfer_return(value);return;}
    if(value->entry.kind>=18){nr_effect_probe_observe(value);return;}
    value->sequence=++lineage_sequence;lineage_ring[(lineage_sequence-1)%1024]=*value;
    if(lineage_sequence>1024)capture_status.dropped++;
    if(value->state==NR_CALL_ABANDONED)capture_status.abandoned++;
    if(value->state==NR_CALL_ORPHAN_RETURN)capture_status.orphaned++;
    if(value->state==NR_CALL_DEPTH_OVERFLOW)capture_status.depth_overflow++;
    nr_creation_observe(value);
    nr_lifecycle_observe(value);
}
static void lineage_emit(nr_lineage_record *value) {AcquireSRWLockExclusive(&hook_lock);lineage_emit_locked(value);ReleaseSRWLockExclusive(&hook_lock);}
static void lineage_context(nr_lineage_context *out) {
    uintptr_t root=0,world=0,player=0,actor=0,manager=0,again=0;uint32_t bits=0;
    memset(out,0,sizeof(*out));
    if(lineage_read(&root,(uintptr_t)lineage_image+expected_lineage_profile.game_data_rva,8) && root)bits|=1;
    if(root && lineage_read(&player,root+8,8) && player && player<0x800000000000ULL-0x1d8) {bits|=2;out->local_inventory=player+0x1d8;}
    if(lineage_read(&world,(uintptr_t)lineage_image+expected_lineage_profile.world_rva,8) && world)bits|=4;
    if(world && world<0x800000000000ULL-0x174f0 && lineage_read(&actor,world+0x174e8,8) && actor)bits|=8;
    if(lineage_read(&manager,(uintptr_t)lineage_image+expected_lineage_profile.item_manager_rva,8) && manager)bits|=16;
    if(player && lineage_read(out->player_raw,player,sizeof(out->player_raw)))bits|=32;
    if(actor && lineage_read(out->actor_raw,actor,sizeof(out->actor_raw)))bits|=64;
    out->game_data=root;out->player_data=player;out->world=world;out->actor=actor;out->item_manager=manager;
    if(!lineage_read(&again,(uintptr_t)lineage_image+expected_lineage_profile.game_data_rva,8) || again!=root ||
       (root && (!lineage_read(&again,root+8,8) || again!=player)) ||
       !lineage_read(&again,(uintptr_t)lineage_image+expected_lineage_profile.world_rva,8) || again!=world ||
       (world && (!lineage_read(&again,world+0x174e8,8) || again!=actor)) ||
       !lineage_read(&again,(uintptr_t)lineage_image+expected_lineage_profile.item_manager_rva,8) || again!=manager)bits=0;
    out->readable=bits;
}
static void lineage_item_at(nr_lineage_item *out,uintptr_t address,uintptr_t manager) {
    unsigned char again[16];uint32_t handle=0;uintptr_t pointer=0,vtable=0;
    memset(out,0,sizeof(*out));out->address=address;
    if(!lineage_read(out->raw,address,sizeof(out->raw)) || !lineage_read(again,address,16) || memcmp(out->raw,again,16))return;
    out->readable=1;memcpy(&handle,out->raw+8,4);memcpy(&vtable,out->raw,8);
    if(vtable==(uintptr_t)lineage_image+0x2c32488)out->readable|=2;
    if(manager && manager<0x800000000000ULL-0x8008 && (handle&0xf0000000)==0x80000000 && (handle&0xffff)<4096 &&
       lineage_read(&pointer,manager+8+(size_t)(handle&0xffff)*8,8) && pointer==address)out->readable|=4;
}
static void lineage_item_handle(nr_lineage_item *out,uintptr_t manager,uint32_t handle) {
    uintptr_t address=0;uint32_t actual=0;memset(out,0,sizeof(*out));
    if(!manager || manager>=0x800000000000ULL-0x8008 || (handle&0xf0000000)!=0x80000000 || (handle&0xffff)>=4096 ||
       !lineage_read(&address,manager+8+(size_t)(handle&0xffff)*8,8))return;
    lineage_item_at(out,address,manager);memcpy(&actual,out->raw+8,4);
    if(actual!=handle)out->readable=0;
}
static void lineage_snapshot(nr_lineage_record *v,int after) {
    if(v->entry.kind==30){parry_snapshot(v,after);return;}
    if(v->entry.kind==29){rescue_snapshot(v,after);return;}
    if(v->entry.kind>=18){nr_effect_probe_snapshot(v,after);return;}
    nr_lineage_context *context=after?&v->context_after:&v->context_before;
    nr_lineage_item *item=after?&v->item_after:&v->item_before,*source=after?&v->source_item_after:&v->source_item_before;
    unsigned char *inventory=after?v->inventory_after:v->inventory_before;uint32_t input=0,from=0,status=0,shift=after?4:0,kind=v->entry.kind-11;
    uintptr_t manager;
    lineage_context(context);manager=(uintptr_t)context->item_manager;
    if(kind>=5) {
        if(lineage_read(inventory,context->game_data+0xd0,80))v->readable|=1U<<shift;
        return;
    }
    if(kind==0 || kind==1 || kind==2) {
        if(lineage_read(&input,(uintptr_t)v->entry.args[1],4))v->readable|=2U<<shift;
        if(kind==1 || kind==2)manager=(uintptr_t)v->entry.args[0];
        lineage_item_handle(item,manager,input);
    } else if(kind==4) {
        lineage_item_at(item,(uintptr_t)v->entry.args[0],manager);memcpy(&input,item->raw+12,4);
        if(item->readable)v->readable|=2U<<shift;
    }
    if(kind==2) {
        if(lineage_read(&from,(uintptr_t)v->entry.args[2],4))v->readable|=4U<<shift;
        lineage_item_handle(source,manager,from);
    }
    if(kind==0 && v->entry.args[0]<0x800000000000ULL-0x308) {
        uintptr_t owner=(uintptr_t)v->entry.args[0];unsigned char again[80];
        if(lineage_read(inventory,owner+0x1c8,80) && lineage_read(again,owner+0x1c8,80) && !memcmp(inventory,again,80))v->readable|=1U<<shift;
        if(lineage_read(&status,owner+0x304,4))v->readable|=8U<<shift;
        if(after && (v->readable&16) && v->return_value<4096) {
            uint32_t primary=0,alternate=0,index=(uint32_t)v->return_value;uintptr_t array=0,address;
            memcpy(&primary,inventory+0x1c,4);memcpy(&alternate,inventory+0xc,4);
            if(primary<=4096 && alternate<=4096 && primary+alternate<=4096 && index<primary+alternate) {
                if(index<primary)memcpy(&array,inventory+0x40,8);else {index-=primary;memcpy(&array,inventory+0x30,8);}
                address=array+(size_t)index*20;v->returned_entry_address=address;
                if(array<0x800000000000ULL-81920 && lineage_read(v->returned_entry,address,20) && lineage_read(again,owner+0x1c8,80) && !memcmp(inventory,again,80))v->returned_entry_readable=1;
            }
        }
    }
    if(after){v->input_after=input;v->source_after=from;v->status_after=status;}
    else {v->input_before=input;v->source_before=from;v->status_before=status;}
}
void nr_lineage_entry_callback(uint64_t a,uint64_t b,uint64_t c,uint64_t d,const void *probe,uint32_t index) {
    DWORD error=GetLastError();nr_lineage_record value={0};tracked_thread *thread;uintptr_t rsp;uint32_t parent;
    InterlockedIncrement(&entered);
    if(index>=active_lineage_count)goto done;
    rsp=(uintptr_t)probe+active_lineage_sites[index].entry_rsp_bias;thread=current_tracking;
    while(thread && thread->lineage_depth && thread->lineage[thread->lineage_depth-1].entry_rsp<=rsp) {
        nr_lineage_record lost=thread->lineage[--thread->lineage_depth];lost.state=NR_CALL_ABANDONED;lost.reason=NR_REASON_STACK_UNWOUND;lost.return_ms=GetTickCount64();lineage_emit(&lost);InterlockedDecrement(&capture_pending);
    }
    if(active_lineage_count>=18 && index>=14 && index<=16)
        ground_visit(active_lineage_sites[index].kind,(unsigned char*)(uintptr_t)b,
                     thread?thread->lineage:NULL,thread?thread->lineage_depth:0);
    if(!InterlockedCompareExchange(&capture_tracking,0,0))goto done;
    thread=tracking_thread();value.entry.monotonic_ms=GetTickCount64();value.entry.thread=GetCurrentThreadId();value.entry.kind=active_observation_kind?active_observation_kind:11+index;
    value.entry.args[0]=a;value.entry.args[1]=b;value.entry.args[2]=c;value.entry.args[3]=d;
    value.entry.stack_readable=(uint32_t)lineage_read(value.entry.stack,rsp,sizeof(value.entry.stack));value.entry_rsp=rsp;
    if((value.entry.kind==29 || value.entry.kind==30) && value.entry.stack_readable && value.entry.stack[0]>=(uintptr_t)lineage_image &&
       value.entry.stack[0]-(uintptr_t)lineage_image<expected_lineage_profile.image_size)
        value.entry.reserved=(uint32_t)(value.entry.stack[0]-(uintptr_t)lineage_image);
    AcquireSRWLockExclusive(&hook_lock);value.entry.ordinal=++raw_ordinal;value.call_id=raw_ordinal;raw_ring[(raw_ordinal-1)%256]=value.entry;ReleaseSRWLockExclusive(&hook_lock);
    if(!thread || thread->lineage_depth==32){value.state=NR_CALL_DEPTH_OVERFLOW;value.reason=NR_REASON_TRACKING_FULL;lineage_emit(&value);goto done;}
    value.depth=thread->lineage_depth;value.parent_id=value.depth?thread->lineage[value.depth-1].call_id:0;
    if(index<12) {
        value.depth=0;value.parent_id=0;
        for(parent=0;parent<thread->lineage_depth;parent++)if(thread->lineage[parent].entry.kind<=22){value.depth++;value.parent_id=thread->lineage[parent].call_id;}
    } else if(index<18) {
        nr_pickup_observation_enter(&value);
        nr_transfer_enter(&value);
        if(active_lineage_sites[index].mode==3)goto done;
    }
    if(index==11 && !lineage_read(value.reserved+1,rsp+0x68,4)){value.state=NR_CALL_ABANDONED;lineage_emit(&value);goto done;}
    if(index==5 || index==6)nr_lifecycle_enter(value.call_id,value.entry.kind);
    if(index==8)for(parent=thread->lineage_depth;parent;parent--)if(thread->lineage[parent-1].entry.kind==18 || thread->lineage[parent-1].entry.kind==22) {
        value.context_before.actor=thread->lineage[parent-1].entry.args[thread->lineage[parent-1].entry.kind==22?2:0];break;
    }
    lineage_snapshot(&value,0);
    /* Resolve direct local additions before the engine copies the item.
     * Keep the before/after receipt consistent with the committed slots. */
    if(value.entry.kind==11 && c==1 && a && a==value.context_before.local_inventory &&
       (value.context_before.readable&31)==31 && value.item_before.readable==7 &&
       (value.readable&11)==11 && !value.status_before &&
       !nr_transfer_pending_handle(value.input_before) &&
       nr_first_inventory((unsigned char*)(uintptr_t)value.item_before.address,value.item_before.raw))
        lineage_snapshot(&value,0);
    thread->lineage[thread->lineage_depth++]=value;InterlockedIncrement(&capture_pending);
done:InterlockedDecrement(&entered);SetLastError(error);
}
void nr_lineage_return_callback(uint64_t result,const void *probe,uint32_t index,uint32_t float_bits) {
    DWORD error=GetLastError();uintptr_t rsp;uint64_t caller=0;uint32_t i;int found=-1;tracked_thread *thread=current_tracking;nr_lineage_record value={0};
    InterlockedIncrement(&entered);if(index>=active_lineage_count)goto done;
    rsp=(uintptr_t)probe+active_lineage_sites[index].return_stack_delta;
    if(thread && lineage_read(&caller,rsp,8))for(i=thread->lineage_depth;i>0;i--)if(thread->lineage[i-1].entry_rsp==rsp &&
       thread->lineage[i-1].entry.stack[0]==caller && thread->lineage[i-1].entry.kind==(active_observation_kind?active_observation_kind:11+index)){found=(int)i-1;break;}
    if(found>=0) {
        while(thread->lineage_depth>(uint32_t)found+1){value=thread->lineage[--thread->lineage_depth];value.state=NR_CALL_ABANDONED;value.reason=NR_REASON_STACK_UNWOUND;value.return_ms=GetTickCount64();lineage_emit(&value);InterlockedDecrement(&capture_pending);}
        value=thread->lineage[--thread->lineage_depth];value.state=NR_CALL_RETURNED;value.return_value=result;value.return_ms=GetTickCount64();
        if(index>=7)value.reserved[0]=float_bits;
        lineage_snapshot(&value,1);lineage_emit(&value);InterlockedDecrement(&capture_pending);
    } else if(InterlockedCompareExchange(&capture_tracking,0,0)) {
        value.state=NR_CALL_ORPHAN_RETURN;value.entry.kind=active_observation_kind?active_observation_kind:11+index;value.entry_rsp=rsp;value.return_ms=GetTickCount64();value.return_value=result;lineage_emit(&value);
    }
done:InterlockedDecrement(&entered);SetLastError(error);
}
static int lineage_pages(code_pages *pages) {
    uint32_t n,j,i;memset(pages,0,sizeof(*pages));
    for(n=0;n<lineage_patch_count;n++)for(j=0;j<2;j++) {
        uintptr_t page=((uintptr_t)lineage_patches[n].address+(j?lineage_patches[n].size-1:0))&~(uintptr_t)4095;int found=0;
        for(i=0;i<pages->count;i++)if(pages->address[i]==(void*)page)found=1;
        if(found)continue;i=pages->count;if(i>=32){(void)pages_restore(pages);return 0;}
        if(!VirtualProtect((void*)page,4096,PAGE_EXECUTE_READWRITE,&pages->protection[i])){(void)pages_restore(pages);return 0;}
        pages->address[i]=(void*)page;pages->count++;
    }
    return 1;
}
static int lineage_replace(int adding) {
    code_pages pages;uint32_t i;int quiet,ok=1,resumed,protected_ok;
    if(!lineage_pages(&pages))return NR_FAILED;
    quiet=quiet_begin();if(quiet!=1){protected_ok=pages_restore(&pages);return quiet<0 || !protected_ok?NR_UNCERTAIN:NR_FULL;}
    for(i=0;i<lineage_patch_count;i++)if(memcmp(lineage_patches[i].address,adding?lineage_patches[i].original:lineage_patches[i].redirect,lineage_patches[i].size))ok=0;
    if(ok && !shared_valid(adding))ok=0;
    if(ok && shared_switch(adding)!=1)ok=0;
    if(ok) {
        for(i=0;i<lineage_patch_count;i++)memcpy(lineage_patches[i].address,adding?lineage_patches[i].redirect:lineage_patches[i].original,lineage_patches[i].size);
        installed=adding;
        for(i=0;i<lineage_patch_count;i++)if(quiet_flush(GetCurrentProcess(),lineage_patches[i].address,lineage_patches[i].size)<0)ok=0;
    }
    resumed=quiet_release();protected_ok=pages_restore(&pages);
    return ok && resumed && protected_ok?(adding?NR_PENDING:NR_APPLIED):NR_UNCERTAIN;
}
static void lineage_jump(unsigned char *out,uint32_t size,void *target) {
    memset(out,0x90,size);out[0]=0xff;out[1]=0x25;memset(out+2,0,4);memcpy(out+6,&target,8);
}
static int lineage_start_group(void *module,const void *profile,const void *expected,size_t profile_size,const nr_lineage_site *sites,uint32_t count) {
    uint32_t i;int result=NR_UNSUPPORTED;unsigned char *base=module,*memory=NULL;DWORD old;HMODULE pin;
    capture_refused_rva=0;
    if(!base || !profile || memcmp(profile,expected,profile_size) || !quiet_prepare())return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&hook_lock);
    if(installed || capture_pending || nr_thunk_active){result=NR_STALE;goto done;}
    shared_count=0;
    __try {
        IMAGE_DOS_HEADER *dos=(IMAGE_DOS_HEADER*)base;IMAGE_NT_HEADERS64 *pe;
        if(dos->e_magic!=IMAGE_DOS_SIGNATURE || dos->e_lfanew<0 || dos->e_lfanew>0x100000)goto done;
        pe=(IMAGE_NT_HEADERS64*)(base+dos->e_lfanew);
        if(pe->Signature!=IMAGE_NT_SIGNATURE || pe->FileHeader.Machine!=IMAGE_FILE_MACHINE_AMD64 || pe->OptionalHeader.Magic!=IMAGE_NT_OPTIONAL_HDR64_MAGIC || pe->OptionalHeader.SizeOfImage!=expected_lineage_profile.image_size || pe->FileHeader.TimeDateStamp!=expected_lineage_profile.pe_timestamp)goto done;
        for(i=0;i<count;i++) {
            int shared=shared_prepare(base,sites[i].entry_rva,sites[i].entry_prefix,sites[i].entry_size);
            if(shared<0 || (!shared && memcmp(base+sites[i].entry_rva,sites[i].entry_prefix,sites[i].entry_size))){capture_refused_rva=sites[i].entry_rva;goto done;}
            if(shared && sites[i].mode!=0 && sites[i].mode!=3 && sites[i].mode!=4)goto done;
            if((!shared || sites[i].mode!=3) && memcmp(base+sites[i].return_rva,sites[i].return_prefix,sites[i].return_size)){capture_refused_rva=sites[i].return_rva;goto done;}
        }
        if(sites==expected_rescue_capture_profile.sites) {
            for(i=0;i<sizeof(rescue_capture_anchors)/sizeof(rescue_capture_anchors[0]);i++)if(!capture_source_match(base,rescue_capture_anchors[i].rva,rescue_capture_anchors[i].bytes,rescue_capture_anchors[i].size))goto done;
        } else if(count==1) {
            for(i=0;i<sizeof(parry_capture_anchors)/sizeof(parry_capture_anchors[0]);i++)if(!capture_source_match(base,parry_capture_anchors[i].rva,parry_capture_anchors[i].bytes,parry_capture_anchors[i].size))goto done;
        } else for(i=0;i<sizeof(lineage_anchors)/sizeof(lineage_anchors[0]);i++)if(!capture_source_match(base,lineage_anchors[i].rva,lineage_anchors[i].bytes,lineage_anchors[i].size))goto done;
        if(count>=19)for(i=0;i<sizeof(rescue_capture_anchors)/sizeof(rescue_capture_anchors[0]);i++)if(!capture_source_match(base,rescue_capture_anchors[i].rva,rescue_capture_anchors[i].bytes,rescue_capture_anchors[i].size))goto done;
        if(count==20)for(i=0;i<sizeof(parry_capture_anchors)/sizeof(parry_capture_anchors[0]);i++)if(!capture_source_match(base,parry_capture_anchors[i].rva,parry_capture_anchors[i].bytes,parry_capture_anchors[i].size))goto done;
        if(count>=7)for(i=0;i<sizeof(lifecycle_anchors)/sizeof(lifecycle_anchors[0]);i++)if(!capture_source_match(base,lifecycle_anchors[i].rva,lifecycle_anchors[i].bytes,lifecycle_anchors[i].size))goto done;
        if(count>=11)for(i=0;i<sizeof(effect_anchors)/sizeof(effect_anchors[0]);i++)if(!capture_source_match(base,effect_anchors[i].rva,effect_anchors[i].bytes,effect_anchors[i].size))goto done;
        if(count>=12)for(i=0;i<sizeof(marker_capture_anchors)/sizeof(marker_capture_anchors[0]);i++)if(!capture_source_match(base,marker_capture_anchors[i].rva,marker_capture_anchors[i].bytes,marker_capture_anchors[i].size))goto done;
        if(count>=18)for(i=0;i<sizeof(transfer_capture_anchors)/sizeof(transfer_capture_anchors[0]);i++)if(!capture_source_match(base,transfer_capture_anchors[i].rva,transfer_capture_anchors[i].bytes,transfer_capture_anchors[i].size))goto done;
    } __except(EXCEPTION_EXECUTE_HANDLER) {goto done;}
    memory=VirtualAlloc(NULL,count*256,MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE);if(!memory){result=NR_FAILED;goto done;}
    lineage_patch_count=0;lineage_memory=memory;lineage_memory_size=count*256;
    for(i=0;i<count;i++) {
        const nr_lineage_site *p=&sites[i];lineage_patch *entry;unsigned char *tramp=memory+i*256;
        nr_shared_link *shared=shared_find(p->entry_rva);
        if(shared) {
            shared->observer=(void*)(uintptr_t)lineage_entries[i];
            nr_lineage_trampolines[i]=(void*)(uintptr_t)shared->info.original;
            nr_lineage_return_trampolines[i]=tramp+128;
            if(p->mode==0 || p->mode==4) {
                lineage_patch *exit=&lineage_patches[lineage_patch_count++];
                exit->address=base+p->return_rva;exit->size=p->return_size;exit->trampoline=tramp+128;
                memcpy(exit->original,p->return_prefix,p->return_size);lineage_jump(exit->redirect,p->return_size,(void*)(uintptr_t)lineage_returns[i]);
                if(p->mode==4){
                    uint64_t check=(uint64_t)(uintptr_t)(base+0x26909a0);
                    memcpy(tramp+128,p->return_prefix,11);memcpy(tramp+139,"\xff\x15\x02\0\0\0\xeb\x08",8);memcpy(tramp+147,&check,8);
                    lineage_jump(tramp+155,14,base+p->return_rva+p->return_size);
                } else {memcpy(tramp+128,p->return_prefix,p->return_size);lineage_jump(tramp+128+p->return_size,14,base+p->return_rva+p->return_size);}
            }
            continue;
        }
        entry=&lineage_patches[lineage_patch_count++];
        entry->address=base+p->entry_rva;entry->size=p->entry_size;entry->trampoline=tramp;memcpy(entry->original,p->entry_prefix,p->entry_size);lineage_jump(entry->redirect,p->entry_size,(void*)(uintptr_t)lineage_entries[i]);
        nr_lineage_trampolines[i]=tramp;nr_lineage_return_trampolines[i]=tramp+128;
        if(p->mode==4) {
            uint64_t target=(uint64_t)(uintptr_t)(base+NR_DROP_COOKIE_RVA),check=(uint64_t)(uintptr_t)(base+0x26909a0);
            lineage_patch *exit=&lineage_patches[lineage_patch_count++];
            /* Only the pinned drop prologue loads its cookie through RAX.
             * Expand it without a near-allocation or register-clobber guess. */
            memcpy(tramp,p->entry_prefix,11);tramp[11]=0x48;tramp[12]=0xb8;memcpy(tramp+13,&target,8);memcpy(tramp+21,"\x48\x8b\0",3);
            lineage_jump(tramp+24,14,base+p->entry_rva+p->entry_size);
            exit->address=base+p->return_rva;exit->size=p->return_size;exit->trampoline=tramp+128;memcpy(exit->original,p->return_prefix,p->return_size);lineage_jump(exit->redirect,p->return_size,(void*)(uintptr_t)lineage_returns[i]);
            memcpy(tramp+128,p->return_prefix,11);memcpy(tramp+139,"\xff\x15\x02\0\0\0\xeb\x08",8);memcpy(tramp+147,&check,8);
            lineage_jump(tramp+155,14,base+p->return_rva+p->return_size);
        } else if(p->mode==3) {
            memcpy(tramp,p->entry_prefix,p->entry_size);lineage_jump(tramp+p->entry_size,14,base+p->entry_rva+p->entry_size);
            tramp[128]=0xc3;
        } else if(p->mode==2) {
            /* Pinned 510750 leaf: load/test -> non-null float return, or
             * zero return. Both use our common return thunk with original RSP. */
            memcpy(tramp,p->entry_prefix,6);memcpy(tramp+6,"\x0f\x84\x13\0\0\0",6);
            memcpy(tramp+12,p->entry_prefix+8,5);lineage_jump(tramp+17,14,(void*)(uintptr_t)lineage_returns[i]);
            memcpy(tramp+31,"\x0f\x57\xc0",3);lineage_jump(tramp+34,14,(void*)(uintptr_t)lineage_returns[i]);tramp[128]=0xc3;
        } else if(p->mode) {
            memcpy(tramp,p->entry_prefix,9);lineage_jump(tramp+9,14,(void*)(uintptr_t)lineage_returns[i]);
            lineage_jump(tramp+128,14,base+p->return_rva);
        } else {
            lineage_patch *exit=&lineage_patches[lineage_patch_count++];
            memcpy(tramp,p->entry_prefix,p->entry_size);lineage_jump(tramp+p->entry_size,14,base+p->entry_rva+p->entry_size);
            exit->address=base+p->return_rva;exit->size=p->return_size;exit->trampoline=tramp+128;memcpy(exit->original,p->return_prefix,p->return_size);lineage_jump(exit->redirect,p->return_size,(void*)(uintptr_t)lineage_returns[i]);
            memcpy(tramp+128,p->return_prefix,p->return_size);lineage_jump(tramp+128+p->return_size,14,base+p->return_rva+p->return_size);
        }
    }
    if(!VirtualProtect(memory,count*256,PAGE_EXECUTE_READ,&old) || !FlushInstructionCache(GetCurrentProcess(),memory,count*256) ||
       !GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_PIN,(LPCWSTR)(uintptr_t)&nr_lineage_entry_callback,&pin)) {lineage_patch_count=0;VirtualFree(memory,0,MEM_RELEASE);result=NR_FAILED;goto done;}
    lineage_image=base;site=base+sites[0].entry_rva;return_site=base+sites[0].return_rva;lineage_active=1;active_lineage_sites=sites;active_lineage_count=count;
    active_observation_kind=count==1?(sites==expected_rescue_capture_profile.sites?29:30):0;
    InterlockedExchange(&capture_tracking,0);InterlockedExchange(&capture_stop_requested,0);capture_status.abi=1;capture_status.error=0;
    if(count>1)nr_creation_begin(base);
    nr_transfer_begin(base,count>=18);
    nr_pickup_observation_begin(base,count>=18);
    nr_lifecycle_begin(base,count>=7);
    result=lineage_replace(1);
    if(result==NR_PENDING){if(count>=11)memcpy(effect_trampoline_image,memory,count*256);nr_effect_probe_begin(base,count>=11);capture_status.state=NR_CAPTURE_RUNNING;InterlockedExchange(&capture_tracking,1);}
    else if(result!=NR_FULL){capture_status.state=NR_CAPTURE_ERROR;capture_status.error=(uint32_t)result;}
    /* Every prepared executable block remains pinned, including a refused
     * quiet window. A late thunk can never target freed executable memory. */
done:ReleaseSRWLockExclusive(&hook_lock);return result;
}
NR_API int nr_hook_lineage_start(void *module,const nr_lineage_profile *profile) {
    return lineage_start_group(module,profile,&expected_lineage_profile,sizeof(*profile),expected_lineage_profile.sites,5);
}
NR_API int nr_hook_lifecycle_start(void *module,const nr_lifecycle_profile *profile) {
    return lineage_start_group(module,profile,&expected_lifecycle_profile,sizeof(*profile),expected_lifecycle_profile.sites,7);
}
NR_API int nr_hook_effects_start(void *module,const nr_effect_profile *profile) {
    return lineage_start_group(module,profile,&expected_effect_profile,sizeof(*profile),expected_effect_profile.sites,11);
}
NR_API int nr_hook_marker_start(void *module,const nr_marker_capture_profile *profile) {
    return lineage_start_group(module,profile,&expected_marker_capture_profile,sizeof(*profile),expected_marker_capture_profile.sites,12);
}
NR_API int nr_hook_transfer_start(void *module,const nr_transfer_capture_profile *profile) {
    return lineage_start_group(module,profile,&expected_transfer_capture_profile,sizeof(*profile),expected_transfer_capture_profile.sites,18);
}
NR_API int nr_hook_full_start(void *module,const nr_full_capture_profile *profile) {
    return lineage_start_group(module,profile,&expected_full_capture_profile,sizeof(*profile),expected_full_capture_profile.sites,20);
}
NR_API int nr_hook_growth_rescue_start(void *module,const nr_growth_rescue_capture_profile *profile) {
    return lineage_start_group(module,profile,&expected_growth_rescue_capture_profile,sizeof(*profile),expected_growth_rescue_capture_profile.sites,19);
}
NR_API int nr_hook_rescue_start(void *module,const nr_rescue_capture_profile *profile) {
    return lineage_start_group(module,profile,&expected_rescue_capture_profile,sizeof(*profile),expected_rescue_capture_profile.sites,1);
}
NR_API int nr_hook_parry_start(void *module,const nr_parry_capture_profile *profile) {
    return lineage_start_group(module,profile,&expected_parry_capture_profile,sizeof(*profile),expected_parry_capture_profile.sites,1);
}
/* The attack reader uses exactly one captured leaf. Check its complete
 * original or our own installed route, including the null-return tail.
 * The general resource path still requires the complete profile below. */
extern void nr_production_log_wait(const char *,int);
#include "route_health.inc"
int nr_attack_leaf_valid(void *module) {
    const nr_lineage_site *leaf=&expected_effect_profile.sites[10];
    unsigned char *entry=(unsigned char*)module+leaf->entry_rva;
    int valid=0,phase=1;
    AcquireSRWLockShared(&hook_lock);
    __try {
        if(!module || leaf->mode!=2 || leaf->entry_size!=14 ||
           memcmp(entry+14,"\x0f\x57\xc0\xc3",4))goto done;
        phase=2;
        if(!installed){
            valid=!memcmp(entry,leaf->entry_prefix,14);
            goto done;
        }
        phase=3;
        if(!lineage_active || active_lineage_count<11 || active_lineage_count>20 ||
           lineage_image!=module || !capture_tracking || capture_stop_requested ||
           memcmp(active_lineage_sites+10,leaf,sizeof(*leaf)) ||
           !lineage_memory || lineage_memory_size<11*256 ||
           lineage_patch_count>sizeof(lineage_patches)/sizeof(lineage_patches[0]))goto done;
        phase=4;
        for(uint32_t i=0;i<lineage_patch_count;i++){
            const lineage_patch *part=&lineage_patches[i];
            if(part->address!=entry)continue;
            phase=5;
            if(part->size!=14 || memcmp(part->original,leaf->entry_prefix,14))break;
            phase=6;
            if(memcmp(entry,part->redirect,14)){
                /* Accept only the exact complete vanilla getter (tail checked above).
                 * Never call a stale trampoline or modify an unknown replacement. */
                valid=!memcmp(entry,leaf->entry_prefix,14);
                break;
            }
            phase=7;
            valid=part->trampoline==lineage_memory+10*256 &&
                nr_lineage_trampolines[10]==part->trampoline &&
                nr_lineage_return_trampolines[10]==part->trampoline+128 &&
                !memcmp(part->trampoline,effect_trampoline_image+10*256,256);
            break;
        }
    } __except(EXCEPTION_EXECUTE_HANDLER){valid=0;}
done:ReleaseSRWLockShared(&hook_lock);
    if(!valid)nr_production_log_wait("attack_reader_check_failed",phase);
    return valid;
}
NR_API int nr_hook_effects_valid(void *module) {
    uint32_t i;int valid=0;
    AcquireSRWLockShared(&hook_lock);
    __try {
        if(!installed || !lineage_active || active_lineage_count<11 || active_lineage_count>20 || lineage_image!=module || !capture_tracking || capture_stop_requested)goto done;
        if(lineage_patch_count>sizeof(lineage_patches)/sizeof(lineage_patches[0]))goto done;
        for(i=0;i<lineage_patch_count;i++)
            if(memcmp(lineage_patches[i].address,lineage_patches[i].redirect,lineage_patches[i].size))break;
        if((i!=lineage_patch_count || !shared_valid(0) ||
            memcmp(lineage_memory,effect_trampoline_image,active_lineage_count*256)) &&
            !consumer_pairs_valid(lineage_image))goto done;
        for(i=0;i<sizeof(effect_anchors)/sizeof(effect_anchors[0]);i++)if(!capture_source_match(lineage_image,effect_anchors[i].rva,effect_anchors[i].bytes,effect_anchors[i].size))goto done;
        valid=1;
    } __except(EXCEPTION_EXECUTE_HANDLER){valid=0;}
done:ReleaseSRWLockShared(&hook_lock);return valid;
}
NR_API uint32_t nr_hook_lineage_results(nr_lineage_record *out,uint32_t capacity,uint64_t after,nr_lineage_page_info *info) {
    uint64_t first,i;uint32_t count=0;if(!out || !capacity || capacity>32)return 0;
    AcquireSRWLockShared(&hook_lock);first=lineage_sequence>1024?lineage_sequence-1023:1;
    if(info) {
        memset(info,0,sizeof(*info));info->abi=1;info->record_size=sizeof(*out);info->installed=(uint32_t)installed;
        info->tracking=(uint32_t)InterlockedCompareExchange(&capture_tracking,0,0);info->lineage_mode=(uint32_t)lineage_active;
        info->first_sequence=lineage_sequence?first:0;info->last_sequence=lineage_sequence;
    }
    if(after>=first){if(after==UINT64_MAX){ReleaseSRWLockShared(&hook_lock);return 0;}first=after+1;}
    for(i=first;i<=lineage_sequence && count<capacity;i++)out[count++]=lineage_ring[(i-1)%1024];
    if(info)info->count=count;
    ReleaseSRWLockShared(&hook_lock);return count;
}
