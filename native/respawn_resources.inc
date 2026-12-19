/* Game thread only. Keep normal refresh clamp-only. A confirmed death plus
 * a new binding in the same expedition permits one restoration per resource. */
#include "properties.h"
extern void nr_production_log_wait(const char *,int);
typedef struct respawn_bonus {
    int points[2];
    uint32_t rates[2];
    char rate_source[2][128];
} respawn_bonus;
enum { RESPAWN_FAST_MS=2000, RESPAWN_WAIT_MS=30000 };
static struct {
    uint64_t dead_epoch, epoch, until, next, fast_until;
    int32_t level;
    uint64_t returned_ms;
    int effects_lost;
    uint32_t handles[6], selected[2], pending, verified, rates[2];
    int32_t maximum[2], base[2];
    respawn_bonus current, previous;
} recovery;

/* Same local PlayerGameData and level field as the level observer. Read
 * only during recovery. A missing level cannot authorize delayed credit. */
static int32_t respawn_level(uint64_t player_data) {
    int32_t value;
    if(player_data<0x10000 || player_data>=0x800000000000ULL-0x70)return 0;
    __try { memcpy(&value,(const void*)(uintptr_t)(player_data+0x68),sizeof(value)); }
    __except(EXCEPTION_EXECUTE_HANDLER){return 0;}
    return value>0 && value<=30?value:0;
}

static void respawn_observe(const nr_actor_binding *a,const nr_equipment_source *gear,int reset) {
    if(reset){memset(&recovery,0,sizeof(recovery));return;}
    if(!gear->status || !gear->hp_status || gear->actor_epoch!=a->epoch ||
       gear->actor!=(uint64_t)(uintptr_t)a->actor || GetTickCount64()-gear->read_ms>1000)return;
    if(gear->hp==0) {
        if(recovery.dead_epoch!=a->epoch)
            nr_production_log_wait("respawn_zero_hp",(int)a->epoch);
        recovery.dead_epoch=a->epoch;recovery.pending=0;recovery.until=0;
        recovery.returned_ms=0;recovery.effects_lost=0;
    } else if(gear->hp>0 && recovery.dead_epoch==a->epoch && !recovery.returned_ms) {
        /* A respawn can reuse the old actor until publish() discovers the
         * missing effects. A positive HP sample alone cannot tell us which. */
        recovery.returned_ms=GetTickCount64();
    }
}

/* Only called after the owned-effect readback on the game thread. NR_PENDING
 * specifically means an owned node disappeared, and forces a new binding.
 * Ordinary rescue, transient read errors and an unrelated later rotation
 * must never turn an old zero-HP observation into an extra heal. */
static void respawn_effects(const nr_actor_binding *a,uint32_t status) {
    if(!recovery.returned_ms || recovery.dead_epoch!=a->epoch || recovery.effects_lost)return;
    if(GetTickCount64()-recovery.returned_ms>1000 || status==NR_APPLIED){
        nr_production_log_wait(status==NR_APPLIED?"respawn_same_actor_retained":"respawn_readback_expired",(int)a->epoch);
        recovery.dead_epoch=0;recovery.returned_ms=0;
    } else if(status==NR_PENDING){
        recovery.effects_lost=1;
        nr_production_log_wait("respawn_same_actor_rebuilt",(int)a->epoch);
    }
}

static void respawn_rotate(const nr_actor_binding *before,const nr_actor_binding *after) {
    respawn_bonus prior=recovery.current;
    int died=recovery.dead_epoch==before->epoch && before->epoch && after->epoch!=before->epoch &&
        (!recovery.returned_ms || (recovery.effects_lost && GetTickCount64()-recovery.returned_ms<=6000));
    memset(&recovery,0,sizeof(recovery));
    if(died){
        uint64_t now=GetTickCount64();
        recovery.previous=prior;recovery.epoch=after->epoch;
        recovery.fast_until=now+RESPAWN_FAST_MS;recovery.until=now+6000;
        nr_production_log_wait("respawn_new_actor",(int)after->epoch);
    }
}

/* Note only successful growth projections. A cost or an unrelated status
 * cannot authorize a refill. Vigor/Mind recalculate the cap asynchronously. */
void nr_respawn_bonus(const nr_actor_binding *a,const char *source,const nr_effect_payload *p) {
    int attributes=!strcmp(source,"attributes");
    if(!attributes && strncmp(source,"positive:",9))return;
    for(unsigned j=0;j<2;j++){
        uint32_t rate=0,bit=1u<<j;int points=0,match=0;
        if(p)for(unsigned i=0;i<p->count;i++){
            const nr_scalar_field *f=&p->fields[i];
            if(attributes && f->format==NR_S8 && f->offset==798+j)points=(int)(int8_t)f->bits;
            if(!attributes && f->format==NR_F32 && f->offset==16+4*j && f->bits>0x3f800000u && f->bits<0x7f800000u)rate=f->bits;
        }
        if(attributes){
            recovery.current.points[j]=points;
            match=points>0 && points==recovery.previous.points[j];
        } else if(rate){
            recovery.current.rates[j]=rate;
            strcpy_s(recovery.current.rate_source[j],128,source);
            match=rate==recovery.previous.rates[j] && !strcmp(source,recovery.previous.rate_source[j]);
        } else {
            if(strcmp(source,recovery.current.rate_source[j]))continue;
            recovery.current.rates[j]=0;
            recovery.current.rate_source[j][0]=0;
        }
        if(a->epoch!=recovery.epoch || !(recovery.pending&bit))continue;
        if(!match){
            if(attributes && recovery.previous.points[j]<=0 && points<=0)continue;
            recovery.pending&=~bit;
            if(!recovery.pending)recovery.until=0;
            continue;
        }
        recovery.verified|=bit;
    }
}

/* Clamp the credit to the old Growth contribution. An unrelated increase
 * to the HP/FP multiplier must not become part of the refill. */
static int32_t respawn_credit(const nr_resource_refresh_result *r,unsigned j) {
    int32_t base_value=recovery.previous.points[j]>0?r->base_value[j]:recovery.base[j];
    float initial_rate,bonus=1.0f,limit;
    memcpy(&initial_rate,&recovery.rates[j],sizeof(float));
    if(recovery.previous.rates[j])memcpy(&bonus,&recovery.previous.rates[j],sizeof(float));
    limit=(float)base_value*(initial_rate*bonus);
    if(!(limit>0 && limit<2147483648.0f))return 0;
    int32_t cap=(int32_t)limit;
    if(cap>r->maximum[j])cap=r->maximum[j];
    return cap>recovery.maximum[j]?cap-recovery.maximum[j]:0;
}

static void respawn_tick(const nr_actor_binding *a,const nr_equipment_source *gear,uint64_t player_data) {
    nr_resource_refresh_result r;uint64_t now;
    if(!recovery.until || recovery.epoch!=a->epoch)return;
    now=GetTickCount64();
    if(now>recovery.until || (recovery.next && (memcmp(gear->handles,recovery.handles,sizeof(recovery.handles)) ||
        memcmp(gear->selected,recovery.selected,sizeof(recovery.selected))))){
        nr_production_log_wait(now>recovery.until?"respawn_expired":"respawn_gear_changed",(int)recovery.pending);
        recovery.pending=0;recovery.until=0;return;
    }
    if(now<recovery.next || (recovery.pending && !(recovery.pending&recovery.verified)))return;
    if(!recovery.next){
        memcpy(recovery.handles,gear->handles,sizeof(recovery.handles));
        memcpy(recovery.selected,gear->selected,sizeof(recovery.selected));
    }
    recovery.next=now+(now<=recovery.fast_until?50:250);
    int32_t level=respawn_level(player_data);
    if(recovery.pending){
        if(recovery.level && level && recovery.level!=level){
            nr_production_log_wait("respawn_level_changed",level);
            recovery.pending=0;recovery.until=0;return;
        }
        if(now>recovery.fast_until && !level)return;
        /* The usual HP-only case needs no extra resource scan until the
         * already observed equipment snapshot actually changes its cap. */
        if(recovery.pending==1 && gear->max_hp==recovery.maximum[0])return;
    }
    int status=nr_resources_preflight(a,&r);
    if(status!=NR_APPLIED){
        /* The first frame can straddle a resource refresh. Retry reads only. */
        if(status==NR_STALE)return;
        if(!recovery.pending){
            nr_production_log_wait("respawn_missing_baseline",(int)a->epoch);
            recovery.until=0;
        }
        return;
    }
    if(!recovery.pending){
        recovery.level=level;
        recovery.until=recovery.fast_until+(level?RESPAWN_WAIT_MS-RESPAWN_FAST_MS:0);
        nr_production_log_wait("respawn_baseline_level",level);
        for(unsigned j=0;j<2;j++){
            /* A projection that beat the initial read is not a baseline. */
            if(recovery.current.points[j]>0 || recovery.current.rates[j])continue;
            recovery.maximum[j]=r.maximum[j];
            recovery.base[j]=r.base_value[j];recovery.rates[j]=r.aggregate_bits[j];
            if(r.maximum[j]>0 && r.current[j]==r.maximum[j] &&
               (recovery.previous.points[j]>0 || recovery.previous.rates[j]))recovery.pending|=1u<<j;
        }
        if(!recovery.pending)recovery.until=0;
        nr_production_log_wait("respawn_full_mask",(int)recovery.pending);
        return;
    }
    for(unsigned j=0;j<2;j++){
        uint32_t bit=1u<<j;int32_t initial=recovery.maximum[j],cur=r.current[j];
        nr_property_action change={0};
        if(!(recovery.pending&bit))continue;
        if(r.maximum[j]<initial || (r.maximum[j]>initial && !(recovery.verified&bit))){
            nr_production_log_wait("respawn_cap_unconfirmed",(int)bit);
            recovery.pending&=~bit;continue;
        }
        if(!(recovery.verified&bit) || r.maximum[j]==initial || r.maximum[j]!=r.expected[j])continue;
        /* A rate and a stat bonus can arrive in different frames. Wait for
         * both, and compensate the total change once. */
        if(recovery.previous.points[j]>0 && (recovery.current.points[j]!=recovery.previous.points[j] ||
           r.base_value[j]<=recovery.base[j]))continue;
        if(recovery.previous.rates[j] && (recovery.current.rates[j]!=recovery.previous.rates[j] ||
           r.aggregate_bits[j]<=recovery.rates[j]))continue;
        int32_t credit=respawn_credit(&r,j);
        recovery.pending&=~bit; /* never replay an uncertain write */
        if(credit<=0)continue;
        if(cur>initial || r.current[0]<=0 || cur<0)continue;
        change.abi=1;change.field=2*j;change.before_bits=(uint32_t)cur;
        change.after_bits=(uint32_t)(cur+credit);
        int result=nr_properties_action(a,&change,0);
        if(result==NR_APPLIED)nr_production_log_wait(j?"respawn_fp_added":"respawn_hp_added",credit);
        else nr_production_log_wait(j?"respawn_fp_skipped":"respawn_hp_skipped",result);
    }
    if(!recovery.pending)recovery.until=0;
}
