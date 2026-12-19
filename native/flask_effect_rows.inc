/* Bounded, read-only follow-up to six flask ailment threshold crossings on the game thread. */
extern void nr_production_log_wait(const char *,int);
typedef struct flask_row_watch {
    uint64_t key,epoch,call,stamp;
    unsigned sample,saw_row,saw_active,incomplete,partial;
} flask_row_watch;
static flask_row_watch row_watches[7];

/* One event-state tag per ailment in native field order. Curse is not in the flask pool. */
static const unsigned event_states[7]={380,2064,379,0,2280,2378,2379};
static void flask_log_rows(const nr_actor_binding *actor,unsigned field,flask_row_watch *w,
                           const nr_ailment_snapshot *snap,int bit) {
    uint64_t call=w->call,elapsed=snap->uptime_ms-w->stamp;
    int active=(snap->values[field].status&2)?(int)snap->values[field].active:-1, frost_row=0;
    uint64_t node=0,next=0,row=0;
    unsigned seen=0,matches=0;
    char msg[192];
    int readable=copy(&node,(unsigned char*)actor->container+8,8);
    while(readable && node && seen<512){
        unsigned flags=0;int id=0;uint16_t state=0;
        readable=copy(&next,(void*)(uintptr_t)(node+0x38),8) && next!=node &&
                 copy(&row,(void*)(uintptr_t)node,8) && row &&
                 copy(&id,(void*)(uintptr_t)(node+8),4) &&
                 copy(&state,(void*)(uintptr_t)(row+0x156),2) &&
                 copy(&flags,(void*)(uintptr_t)(node+0x68),4);
        if(!readable)break;
        if(state==states[field] || state==event_states[field] || (field==4 && id==6820202)){
            if(field==4 && id==6820202)frost_row=1;
            if(matches<8){
                sprintf_s(msg,sizeof(msg),"flask_effect_row call=%llu field=%u ms=%llu id=%d state=%u flags=0x%x",call,field,elapsed,id,(unsigned)state,flags);
                nr_production_log_wait(msg,0);
            }
            matches++;
        }
        seen++;node=next;
    }
    int complete=readable && !node;
    w->saw_active|=active==1;
    w->saw_row|=matches!=0;
    w->incomplete|=!complete || active<0;
    sprintf_s(msg,sizeof(msg),"flask_signals call=%llu field=%u sample=%u ms=%llu bit=%d active=%d frost6820202=%d matches=%u complete=%d left=%d",
              call,field,w->sample,elapsed,bit,active,frost_row?1:complete?0:-1,matches,complete,snap->values[field].remaining);
    nr_production_log_wait(msg,0);
}

static void flask_start_watch(const nr_actor_binding *actor,unsigned field,uint64_t call,
                              const nr_ailment_snapshot *snap,int bit){
    flask_row_watch watch={actor->key,actor->epoch,call,snap->uptime_ms,0,0,0,0,0};
    flask_log_rows(actor,field,&watch,snap,bit);
    AcquireSRWLockExclusive(&lock);
    row_watches[field]=watch;
    ReleaseSRWLockExclusive(&lock);
}

static void flask_follow_rows(const nr_actor_binding *actor,const nr_ailment_snapshot *snap){
    flask_row_watch pending[7];
    AcquireSRWLockShared(&lock);
    memcpy(pending,row_watches,sizeof(pending));
    ReleaseSRWLockShared(&lock);
    for(unsigned field=0;field<7;field++){
        flask_row_watch *w=&pending[field];
        if(!w->call)continue;
        int done=(actor->key!=w->key || actor->epoch!=w->epoch);
        if(!done && snap->uptime_ms>=w->stamp){
            uint64_t elapsed=snap->uptime_ms-w->stamp;
            /* First four scheduler observations, followed by 250 ms and one second. */
            if(w->sample>=4 && elapsed<(w->sample==4?250u:1000u))continue;
            unsigned flags=0;
            int bit=snap->module && copy(&flags,(void*)(uintptr_t)(snap->module+0xb8),4)?(int)((flags>>field)&1u):-1;
            w->sample++;
            flask_log_rows(actor,field,w,snap,bit);
            done=w->sample==6 || (w->partial && elapsed>=250);
            if(done && !w->partial && !w->saw_row && !w->saw_active){
                char msg[128];
                sprintf_s(msg,sizeof(msg),"flask_%s call=%llu field=%u ms=%llu samples=%u",
                          w->incomplete?"window_inconclusive":"threshold_no_status_observed",
                          w->call,field,elapsed,w->sample+1);
                nr_production_log_wait(msg,0);
            }
        }
        AcquireSRWLockExclusive(&lock);
        if(row_watches[field].call==w->call && row_watches[field].epoch==w->epoch){
            if(done)w->call=0;
            row_watches[field]=*w;
        }
        ReleaseSRWLockExclusive(&lock);
    }
}

/* The stock self-infliction rows have both buildup and a status outcome.
 * Leave the last point for that row so the game resolves one crossing. */
static int flask_legacy_buildup(const nr_actor_binding *actor,const nr_ailment_snapshot *before,
                               unsigned field,int amount,accumulate_fn accumulate) {
    static const int rows[]={6820002,6820102,6820302,0,6820202,6820502,6820402};
    if(field>=7 || !rows[field] || amount<=0)return NR_UNSUPPORTED;
    int remaining=before->values[field].remaining;
    if(remaining<=0)return NR_STALE;
    __try {
        if(remaining>amount)
            return accumulate((void*)(uintptr_t)before->module,field,amount)?NR_APPLIED:NR_UNCERTAIN;
        uint64_t loaded=0;
        unsigned char raw[1024];
        uint16_t state=0;
        if(nr_provider_effect_row(rows[field],&loaded,raw)!=NR_APPLIED)return NR_STALE;
        memcpy(&state,raw+0x156,sizeof(state));
        if(state!=states[field])return NR_STALE;
        if(remaining>1 && !accumulate((void*)(uintptr_t)before->module,field,remaining-1))return NR_UNCERTAIN;
        return nr_route_pulse(actor,rows[field],16);
    } __except(EXCEPTION_EXECUTE_HANDLER){return NR_UNCERTAIN;}
}


/* Reuse the stock self-infliction chain at the crossing. Its cycle executes
 * on the game's next effect update; do not consume the last resistance point
 * or apply HP/FP damage independently of that update. */
static int flask_apply_buildup(const nr_actor_binding *a,const nr_ailment_snapshot *b,
                               unsigned field,int amount,accumulate_fn accumulate,uint64_t call){
    if(field>=7 || field==3 || amount<=0 || b->values[field].remaining<=0)return NR_STALE;
    int remaining=b->values[field].remaining;
    /* The negative trial ships one-shot native emitters for integer buildup.
     * Older profiles retain their prior route. Never retry a submitted pulse. */
    uint64_t check=0;unsigned char bytes[1024];
    if(nr_provider_effect_row(9694230,&check,bytes)==NR_APPLIED){
        if(amount>256)return NR_UNSUPPORTED;
        int emitter=9700000+(int)field*512+(amount-1)*2;
        if(nr_provider_effect_row(emitter,&check,bytes)!=NR_APPLIED)return NR_STALE;
        uint32_t target=0;memcpy(&target,bytes+0x128,4);
        if(target!=(uint32_t)emitter+1 || nr_provider_effect_row(emitter+1,&check,bytes)!=NR_APPLIED)return NR_STALE;
        uint16_t state=0;memcpy(&state,bytes+0x156,2);
        if(state!=states[field])return NR_STALE;
        int submitted=nr_route_pulse(a,emitter,16);
        char line[128];
        sprintf_s(line,sizeof(line),"flask_native_cycle call=%llu field=%u emitter=%d amount=%d remaining_before=%d",call,field,emitter,amount,remaining);
        nr_production_log_wait(line,submitted);
        return submitted;
    }
    if(!accumulate)return NR_STALE;
    if(remaining>amount)return flask_legacy_buildup(a,b,field,amount,accumulate);
    int id=9694210+(int)field;
    uint64_t row=0;unsigned char raw[1024];
    if(nr_provider_effect_row(id,&row,raw)!=NR_APPLIED)return flask_legacy_buildup(a,b,field,amount,accumulate);
    __try {
        if(remaining>1 && !accumulate((void*)(uintptr_t)b->module,field,remaining-1))return NR_UNCERTAIN;
    } __except(EXCEPTION_EXECUTE_HANDLER){return NR_UNCERTAIN;}
    int result=nr_route_pulse(a,id,16);
    char msg[112];
    sprintf_s(msg,sizeof(msg),"flask_stock_cycle call=%llu field=%u emitter=%d remaining_before=%d",call,field,id,remaining);
    nr_production_log_wait(msg,result);
    return result;
}

/* Consume each validated native drink once. The helper may archive these events
 * later, but it must not be on the timing path of the effect. */
static uint64_t flask_local_cursor;
static unsigned flask_pair_mask(const nr_marker_event *e){
    static const unsigned char masks[]={
#include "flask_pairs.inc"
    };
    unsigned mask=0;
    if(!e->equipment_valid || !e->equipment.hp_status || e->equipment.hp<=0)return 0;
    for(unsigned i=0;i<6;i++){
        const nr_marker_item *it=e->items+i;
        int id=it->attachments[1];
        if(it->definition && it->handle!=UINT32_MAX && it->handle==e->equipment.handles[i] &&
           id>=9880056 && id<=9880085)mask|=masks[id-9880056];
    }
    return mask;
}
static void flask_local_phase(const nr_actor_binding *a,const nr_ailment_snapshot *snap){
    nr_flask_event e;
    AcquireSRWLockExclusive(&lock);
    if(!ready || lost || flask_local_cursor>=sequence){
        ReleaseSRWLockExclusive(&lock);return;
    }
    e=events[flask_local_cursor%NR_FLASK_CAPACITY];
    flask_local_cursor++;
    ReleaseSRWLockExclusive(&lock);
    const nr_marker_event *c=&e.context;
    if(c->sequence!=flask_local_cursor || c->actor_key!=a->key || c->actor_epoch!=a->epoch ||
       c->steam_id!=account || c->equipment.actor!=(uint64_t)(uintptr_t)a->actor ||
       c->equipment.actor_epoch!=a->epoch || snap->uptime_ms<c->returned_ms ||
       snap->uptime_ms-c->returned_ms>=2500)return;
    unsigned mask=flask_pair_mask(c);
    if(!mask)return;
    uint64_t check=0;unsigned char bytes[1024];
    if(nr_provider_effect_row(9694230,&check,bytes)!=NR_APPLIED)return;
    for(unsigned f=0;f<7;f++)if(mask&(1u<<f)){
        const nr_ailment_value *v=snap->values+f,*orig=e.observation.values+f;
        if(orig->status!=7 || orig->immune || orig->active || v->status!=7 || v->immune || v->active ||
           orig->threshold!=v->threshold || v->threshold<=0 || v->remaining<=0)continue;
        int amount=(int)((int64_t)v->threshold*30/100);
        if(amount<=0)continue;
        int status=flask_apply_buildup(a,snap,f,amount,NULL,c->call_id);
        if(status!=NR_APPLIED){
            char msg[120];sprintf_s(msg,sizeof(msg),"flask_local_failed call=%llu field=%u amount=%d",c->call_id,f,amount);
            nr_production_log_wait(msg,status);continue;
        }
        nr_ailment_snapshot after;
        if(capture(a,&after)!=NR_APPLIED)continue;
        unsigned flags=0;
        int bit=after.module && copy(&flags,(void*)(uintptr_t)(after.module+0xb8),4)?(int)((flags>>f)&1u):-1;
        flask_start_watch(a,f,c->call_id,&after,bit);
        row_watches[f].partial=v->remaining>amount;
    }
}
