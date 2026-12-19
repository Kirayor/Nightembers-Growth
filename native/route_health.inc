#define NR_ROUTE_HEALTH 1
/* Read-only classification. No callback reinstallation or foreign writes. */
enum { ROUTE_MISSING=0, ROUTE_OURS=1, ROUTE_ORIGINAL=2, ROUTE_OTHER=3, ROUTE_DETACHED=4 };
static int route_site(unsigned char *addr) {
    for(uint32_t i=0;i<lineage_patch_count;i++){
        const lineage_patch *p=&lineage_patches[i];
        if(p->address!=addr)continue;
        if(!p->size || p->size>sizeof(p->original))return ROUTE_MISSING;
        if(!memcmp(addr,p->redirect,p->size))return ROUTE_OURS;
        return !memcmp(addr,p->original,p->size)?ROUTE_ORIGINAL:ROUTE_OTHER;
    }
    return ROUTE_MISSING;
}
static int route_entry(unsigned char *base,const nr_lineage_site *s) {
    nr_shared_link *link=shared_find(s->entry_rva);
    nr_shared_info live={0};
    unsigned char *addr=base+s->entry_rva;
    if(!link)return route_site(addr);
    const nr_shared_info *p=&link->info;
    if(!p->stolen || p->stolen>sizeof(p->patch))return ROUTE_MISSING;
    if(memcmp(addr,p->patch,p->stolen))
        return !memcmp(addr,p->before,p->stolen)?ROUTE_ORIGINAL:ROUTE_OTHER;
    if(!link->observer || !shared_query || !shared_query(p->rva,&live) ||
       live.image!=p->image || live.original!=p->original ||
       live.current!=(uint64_t)(uintptr_t)link->observer)return ROUTE_DETACHED;
    return ROUTE_OURS;
}
static int route_snapshot(void) {
    int state=0;
    AcquireSRWLockShared(&hook_lock);
    __try {
        if(installed && lineage_active && capture_tracking && !capture_stop_requested &&
           lineage_image && active_lineage_count>=12 && active_lineage_count<=20 &&
           lineage_patch_count<=sizeof(lineage_patches)/sizeof(lineage_patches[0])){
            const nr_lineage_site *effect=active_lineage_sites+11;
            int attack=route_site(lineage_image+active_lineage_sites[10].entry_rva);
            int enter=route_entry(lineage_image,effect);
            int leave=route_site(lineage_image+effect->return_rva);
            state=attack*100+enter*10+leave;
        }
    } __except(EXCEPTION_EXECUTE_HANDLER){state=0;}
    ReleaseSRWLockShared(&hook_lock);
    return state;
}
void nr_report_route_health(void) {
    static volatile LONG last=-1;
    int state=route_snapshot();
    if(InterlockedExchange(&last,state)!=state)
        nr_production_log_wait("routes_attack_effect_return",state);
}

/* Called under hook_lock. Accept independent, complete known consumer pairs
 * only. Never mix a redirected entry with an original return or vice versa. */
static int consumer_pairs_valid(unsigned char *base) {
    int retained=0;
    for(unsigned i=7;i<=10;i++){
        const nr_lineage_site *s=expected_effect_profile.sites+i;
        if(memcmp(s,active_lineage_sites+i,sizeof(*s)))return 0;
        unsigned char *entry=base+s->entry_rva,*exit=base+s->return_rva;
        if(!memcmp(entry,s->entry_prefix,s->entry_size) &&
           !memcmp(exit,s->return_prefix,s->return_size))continue;
        if(route_site(entry)!=ROUTE_OURS || (i!=10 && route_site(exit)!=ROUTE_OURS))return 0;
        if(!lineage_memory || lineage_memory_size<(i+1)*256 ||
           nr_lineage_trampolines[i]!=lineage_memory+i*256 ||
           nr_lineage_return_trampolines[i]!=lineage_memory+i*256+128 ||
           memcmp(lineage_memory+i*256,effect_trampoline_image+i*256,256))return 0;
        retained++;
    }
    return retained>0;
}
