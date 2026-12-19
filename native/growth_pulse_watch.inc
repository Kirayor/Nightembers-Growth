/* Observe only the local, short-lived state-199 successor. This path is
 * independent of attack getters and never attributes a kill to rune income.
 * All edge state is consumed under marker_lock by the regular game phase. */
static struct pulse_watch {
    uint64_t epoch,actor,run,listener;
    LONG arrivals,accepted;
    int clear;
} watch;
static volatile LONG observed_edges,watch_frames,watch_bad,watch_present,watch_callbacks;
/* Process totals, independent of credit. Multiple direct events between
 * observations cannot all be represented by a single presence bit. */
static volatile LONG shadow_edges,shadow_overlap,shadow_unpaired,shadow_blocked;
extern void nr_report_route_health(void);
static void report_watch(uint64_t now) {
    static LONG prev[4];
    volatile LONG * const totals[]={&shadow_edges,&shadow_overlap,&shadow_unpaired,&shadow_blocked};
    const char * const names[]={"growth_shadow_edges","growth_shadow_overlap",
                                "growth_shadow_direct_without_edge","growth_shadow_blocked"};
    for(int i=0;i<4;i++){
        LONG n=InterlockedCompareExchange(totals[i],0,0);
        if(InterlockedExchange(&prev[i],n)!=n)nr_production_log_wait(names[i],n);
    }
    static volatile LONG64 checked;
    LONG64 stamp=InterlockedCompareExchange64(&checked,0,0);
    if(now>=(uint64_t)stamp+250 && InterlockedCompareExchange64(&checked,(LONG64)now,stamp)==stamp)
        nr_report_route_health();
    static volatile LONG64 last;
    LONG64 prior=InterlockedCompareExchange64(&last,0,0);
    if(now<(uint64_t)prior+10000 || InterlockedCompareExchange64(&last,(LONG64)now,prior)!=prior)return;
    /* Read and report only on the helper thread, never write files from the frame loop. */
    nr_production_log_wait("growth_scan_frames",InterlockedExchange(&watch_frames,0));
    nr_production_log_wait("growth_scan_unreadable",InterlockedExchange(&watch_bad,0));
    nr_production_log_wait("growth_scan_present",InterlockedExchange(&watch_present,0));
    nr_production_log_wait("growth_effect_callbacks",InterlockedExchange(&watch_callbacks,0));
}

static int read_pulse(const nr_actor_binding *actor,uint64_t pulse_row) {
    uint64_t at=0,next,row;
    int32_t id,source;
    unsigned n=0;
    if(!pulse_row || !copy(&at,(uintptr_t)actor->container+8,8))return -1;
    while(at && n++<1024){
        if(!copy(&id,at+8,4))return -1;
        if(id==policy.pulse){
            if(!copy(&source,at+0x78,4) || !copy(&row,at,8) ||
               source!=policy.source || row!=pulse_row)return -1;
            return 1;
        }
        if(!copy(&next,at+0x38,8) || next==at)return -1;
        at=next;
    }
    return at?-1:0;
}

static void observe_edge(int present,uint64_t now,const nr_equipment_source *eq,
                         const nr_marker_item *items,uint64_t creation_epoch,int usable) {
    LONG arrivals=InterlockedCompareExchange(&growth_arrivals,0,0);
    InterlockedIncrement(&watch_frames);
    if(present==1)InterlockedIncrement(&watch_present);
    if(present<0)InterlockedIncrement(&watch_bad);
    int same=watch.actor==owner.key && watch.epoch==owner.epoch && watch.run==started &&
             watch.listener==listener_node;
    int edge=same && watch.clear && present==1;
    int request=edge && arrivals==watch.arrivals;
    LONG accepted=InterlockedCompareExchange(&growth_accepted,0,0);
    LONG direct=same ? accepted-watch.accepted : 0;
    watch.accepted=accepted;
    if(edge)InterlockedIncrement(&shadow_edges);
    if(edge && direct>0)InterlockedIncrement(&shadow_overlap);
    if(direct>edge)InterlockedExchangeAdd(&shadow_unpaired,direct-edge);
    if(edge && !request && !direct)InterlockedIncrement(&shadow_blocked);
    watch.actor=owner.key;watch.epoch=owner.epoch;watch.run=started;
    watch.listener=listener_node;watch.arrivals=arrivals;
    /* Unknown observations never re-arm a pulse, nor does a change of actor. */
    watch.clear=present==0;
    if(!request || !armed || growth_lost || !usable || !creation_epoch ||
       eq->actor!=(uintptr_t)owner.actor || eq->actor_epoch!=owner.epoch ||
       growth_sequence-growth_ack>=NR_MARKER_CAPACITY)return;
    nr_growth_event *out=&growth_events[growth_sequence%NR_MARKER_CAPACITY];
    memset(out,0,sizeof(*out));
    out->route=5; /* observed pulse, no captured application or invented caller */
    out->listener_node=listener_node;out->listener_row=listener_row;
    nr_marker_event *e=&out->context;
    e->sequence=++growth_sequence;
    e->call_id=(1ULL<<62)|now;
    e->entered_ms=e->returned_ms=now;
    e->actor_key=owner.key;e->actor_epoch=owner.epoch;e->steam_id=account;
    e->thread=owner.game_thread_id;e->creation_epoch=creation_epoch;
    e->equipment_valid=1;e->equipment=*eq;memcpy(e->items,items,sizeof(e->items));
    InterlockedIncrement(&observed_edges);
}
