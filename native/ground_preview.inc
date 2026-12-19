/* The existing capture profile names descriptor copy, dispatch and pickup
 * as sites 15, 16 and 17. Both placement paths take their payload from b.
 * Commit before the game copies it. The original custom ID is the receipt,
 * so a second pass over this item never needs a cache keyed by weapon type. */
enum { GROUND_COPY=15, GROUND_DISPATCH=16, GROUND_PICKUP=17 };
typedef struct ground_sample {
    ULONGLONG ms;
    unsigned uid,weapon,flags;
    int source,slots[3],action;
    const char *stage;
} ground_sample;
static SRWLOCK ground_lock=SRWLOCK_INIT;
static ground_sample ground_samples[32];
static unsigned ground_count;
static volatile LONG ground_missed;
void nr_production_log_wait(const char *,int);

/* Reporting is optional and never waits for the logger in an item callback. */
static void ground_note(const char *stage,const unsigned char *d,int source,int action) {
    ground_sample v={0};
    v.ms=GetTickCount64();v.stage=stage;v.source=source;v.action=action;
    memcpy(&v.weapon,d+8,4);memcpy(v.slots,d+0x10,sizeof(v.slots));
    memcpy(&v.flags,d+0x58,4);memcpy(&v.uid,d+0x5c,4);
    if(TryAcquireSRWLockExclusive(&ground_lock)){
        if(ground_count<_countof(ground_samples)){
            ground_samples[ground_count++]=v;
            ReleaseSRWLockExclusive(&ground_lock);
            return;
        }
        ReleaseSRWLockExclusive(&ground_lock);
    }
    InterlockedIncrement(&ground_missed);
}
void nr_ground_flush(void) {
    ground_sample pending[_countof(ground_samples)];
    unsigned n;
    LONG missed=InterlockedExchange(&ground_missed,0);
    AcquireSRWLockExclusive(&ground_lock);
    n=ground_count;
    memcpy(pending,ground_samples,n*sizeof(*pending));ground_count=0;
    ReleaseSRWLockExclusive(&ground_lock);
    if(missed)nr_production_log_wait("ground_trace_lost",(int)missed);
    for(unsigned i=0;i<n;i++){
        const ground_sample *p=&pending[i];
        char line[156];
        if(_snprintf_s(line,sizeof(line),_TRUNCATE,"ground_%s at=%llu uid=%u weapon=%u src=%d slots=%d,%d,%d kind=%u",
            p->stage,p->ms,p->uid,p->weapon,p->source,p->slots[0],p->slots[1],p->slots[2],p->flags&15)>0)
            nr_production_log_wait(line,p->action);
    }
}
static int ground_same_item(const unsigned char *a,const unsigned char *b) {
    /* Preserve every byte of the snapshot check except the observed kind. */
    return !memcmp(a,b,0x58) && !((a[0x58]^b[0x58])&0xf0) && !memcmp(a+0x59,b+0x59,7);
}
static void ground_visit(unsigned stage_kind,unsigned char *d,const nr_lineage_record *parents,uint32_t depth) {
    unsigned char snapshot[96],resolved[96];
    unsigned uid;
    int source,result;
    if(!d || stage_kind<GROUND_COPY || stage_kind>GROUND_PICKUP || !capture_copy(snapshot,d,sizeof(snapshot)))return;
    memcpy(&source,snapshot+0x34,4);
    memcpy(&uid,snapshot+0x5c,4);
    if(stage_kind==GROUND_PICKUP){
        /* A known world pickup already had a preview. An unresolved vanilla
         * item must keep that preview, even at DropPercent=100. Direct awards
         * without a world descriptor still use first_materialized. */
        if(snapshot[0]!=1 || !uid)return;
        ground_note("pickup",snapshot,source,0);
    } else if(depth && uid && snapshot[0]==1 && first_alias_index(source)<0){
        /* Vanilla items have no Growth transfer receipt. Record the actual
         * outgoing slots as well so a later pickup can be checked by UID. */
        for(uint32_t i=depth;i;i--){
            uint32_t parent=parents[i-1].entry.kind;
            if(parent==23 || parent==27){
                ground_note("outgoing",snapshot,source,(int)stage_kind);
                break;
            }
        }
        return;
    }
    if(first_alias_index(source)<0)return;
    memcpy(resolved,snapshot,sizeof(resolved));
    result=stage_kind==GROUND_PICKUP?first_keep_slots(resolved):first_place(resolved,first_random,parents,depth);
    if(!result){
        ground_note("skipped",snapshot,source,(int)stage_kind);
        return;
    }
    /* Never write back a whole descriptor. The source may have changed
     * while generating the draw. Fail locally if it cannot be updated. */
    __try {
        if(!ground_same_item(snapshot,d)){
            ground_note("changed",snapshot,source,(int)stage_kind);
            return;
        }
        if(result==2)memcpy(d+0x10,resolved+0x10,12);
        memcpy(d+0x34,resolved+0x34,4);
        if(memcmp(d+0x10,resolved+0x10,12) || memcmp(d+0x34,resolved+0x34,4)){
            ground_note("unconfirmed",snapshot,source,(int)stage_kind);
            return;
        }
    } __except(EXCEPTION_EXECUTE_HANDLER){
        ground_note("unwritable",snapshot,source,(int)stage_kind);
        return;
    }
    if(stage_kind!=GROUND_PICKUP)nr_transfer_placement_stat(result);
    ground_note(stage_kind==GROUND_COPY?"copy":stage_kind==GROUND_DISPATCH?"dispatch":"unresolved_pickup",
                resolved,source,result);
}
