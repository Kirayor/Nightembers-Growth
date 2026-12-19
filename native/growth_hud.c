#define NR_BUILD
#include "growth_hud.h"
#include "binding_rotation.h"
#include "production_host.h"
#include "provider_sources.h"
#include "scheduler.h"
#include "hud_route.inc"
#include <windows.h>
#include <string.h>
#include <math.h>
static SRWLOCK lock=SRWLOCK_INIT;static unsigned char *image;static nr_hud_profile policy;
static nr_hud_request requested;static nr_hud_status state;static nr_actor_binding owner;
static int copy(void *out,uint64_t at,size_t size) {
    if(at<0x10000 || at>=0x800000000000ULL || size>0x800000000000ULL-at)return 0;
    __try {memcpy(out,(void*)(uintptr_t)at,size);return 1;} __except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
static void unready(uint32_t reason){AcquireSRWLockExclusive(&lock);state.ready=0;state.reason=reason;ReleaseSRWLockExclusive(&lock);}
void nr_hud_new_run(void) {
    AcquireSRWLockExclusive(&lock);memset(&owner,0,sizeof(owner));memset(&requested,0,sizeof(requested));
    memset(&state,0,sizeof(state));state.enabled=image!=NULL;ReleaseSRWLockExclusive(&lock);
}
NR_API int nr_hud_begin(void *module,const nr_hud_profile *input) {
    uint32_t i,j;unsigned char code[64];
    if(!module || !input || state.enabled || input->magic!=0x4e524855 || input->abi!=1 || input->image_size!=0x7c5d600 ||
       input->pe_timestamp!=0x69e0dc2a || input->count!=35 || input->source!=16 || input->first_slot!=60 || input->reserved)return NR_UNSUPPORTED;
    for(i=0;i<sizeof(hud_anchors)/sizeof(hud_anchors[0]);i++)if(!copy(code,(uint64_t)(uintptr_t)module+hud_anchors[i].rva,hud_anchors[i].size) || memcmp(code,hud_anchors[i].bytes,hud_anchors[i].size))return NR_UNSUPPORTED;
    for(i=0;i<35;i++) {
        const nr_hud_group *g=&input->groups[i];float duration;int32_t icon,chain;uint32_t bit;
        memcpy(&duration,g->row+8,4);memcpy(&icon,g->row,4);
        if(g->base!=9600500+(int32_t)i*100 || g->maximum!=(i==34?9u:99u) || g->reserved || icon!=g->icon || icon<0 ||
           duration!=-1.0f || !(g->row[0x353]&8) || !(g->row[0x3c5]&64))return NR_UNSUPPORTED;
        for(j=0;j<5;j++){memcpy(&chain,g->row+(j==0?260:j==4?780:288+j*4),4);if(chain!=-1)return NR_UNSUPPORTED;}
        for(j=0;j<8;j++){const uint32_t offsets[]={16,20,24,56,60,64,68,476};memcpy(&bit,g->row+offsets[j],4);if(bit!=0x3f800000)return NR_UNSUPPORTED;}
    }
    policy=*input;image=module;state.enabled=1;return NR_PENDING;
}
NR_API int nr_hud_enqueue(const nr_hud_request *q) {
    uint32_t i;int result=NR_PENDING;if(!q || q->abi!=1 || q->reserved || q->effects[35] || !q->revision)return NR_UNSUPPORTED;
    for(i=0;i<35;i++)if(q->effects[i] && (q->effects[i]<=policy.groups[i].base || q->effects[i]>policy.groups[i].base+(int32_t)policy.groups[i].maximum))return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&lock);
    if(!state.enabled || !state.ready || q->process_started!=state.process_started || q->actor_key!=state.actor_key || q->actor_epoch!=state.actor_epoch || q->steam_id!=state.steam_id ||
       q->observed_ms>GetTickCount64() || GetTickCount64()-q->observed_ms>=2500 || q->revision<requested.revision)result=NR_STALE;
    else if(q->revision==requested.revision && memcmp(q->effects,requested.effects,sizeof(q->effects)))result=NR_STALE;
    else {requested=*q;state.requested_revision=q->revision;}
    ReleaseSRWLockExclusive(&lock);return result;
}
NR_API int nr_hud_read(nr_hud_status *out) {
    if(!out)return NR_UNSUPPORTED;AcquireSRWLockShared(&lock);*out=state;ReleaseSRWLockShared(&lock);out->abi=1;out->read_ms=GetTickCount64();return NR_APPLIED;
}
int nr_hud_bind(const nr_actor_binding *actor,uint64_t process,uint64_t steam) {
    int result;if(!state.enabled)return NR_APPLIED;
    if(!actor || !nr_route_actor_valid(actor))return NR_UNSUPPORTED;
    if(owner.key)return owner.key==actor->key && owner.epoch==actor->epoch?NR_APPLIED:NR_STALE;
    result=nr_reserve_hud_slots(actor->key,actor->epoch);if(result!=NR_APPLIED)return result;
    AcquireSRWLockExclusive(&lock);owner=*actor;state.process_started=process;state.actor_key=actor->key;state.actor_epoch=actor->epoch;state.steam_id=steam;ReleaseSRWLockExclusive(&lock);
    return NR_APPLIED;
}
int nr_hud_rotate_binding(const nr_actor_binding *before,const nr_actor_binding *after,int commit) {
    int result=NR_APPLIED;if(!state.enabled)return result;
    AcquireSRWLockExclusive(&lock);
    if(!owner.key){ReleaseSRWLockExclusive(&lock);return NR_APPLIED;}
    if(owner.key!=before->key || owner.epoch!=before->epoch)result=NR_STALE;
    else if(commit) {
        owner=*after;state.actor_key=after->key;state.actor_epoch=after->epoch;state.ready=0;
        state.requested_revision=state.finished_revision=0;memset(&requested,0,sizeof(requested));
        if(before->container!=after->container)memset(&owner,0,sizeof(owner));
    }
    ReleaseSRWLockExclusive(&lock);return result;
}
static int scan(const nr_actor_binding *a,uint32_t absent[35]) {
    uint64_t at=0,next,row,node_id,row_id;uint32_t visited=0,i,j,flags;int32_t id,icons[4];float seconds;
    for(i=0;i<35;i++)absent[i]=1;
    if(!copy(&at,(uint64_t)(uintptr_t)a->container+8,8))return 0;
    while(at && visited++<4096) {
        unsigned char row_flags,encoded;
        if(!copy(&next,at+0x38,8) || next==at || !copy(&row,at,8) || !copy(&flags,at+0x68,4) || !copy(&id,at+8,4) ||
           !copy(&seconds,at+0x4c,4) || !isfinite(seconds) || !copy(&row_flags,row+0x353,1) || !copy(&encoded,row+0x3c5,1))return 0;
        /* Exact collector admission: negative time without permanent display
         * cannot enter its vector. Inactive nodes are conservatively retained. */
        if(seconds<0 && !(row_flags&8)){at=next;continue;}
        if(id>=9600500 && id<9604000) {
            i=(uint32_t)(id-9600500)/100;
            if(nr_isolated_node_identity(a,60+i,&node_id,&row_id)!=NR_APPLIED || node_id!=at || row_id!=row || !(encoded&64))absent[i]=0;
        }
        if(!(encoded&64)) {
            const uint32_t offsets[]={0,0x118,0x254,0x1d8};
            for(j=0;j<4;j++)if(!copy(icons+j,row+offsets[j],4))return 0;
            for(i=0;i<35;i++)for(j=0;j<4;j++)if(icons[j]>=0 && icons[j]==policy.groups[i].icon)absent[i]=0;
        }
        at=next;
    }
    return !at;
}
void nr_hud_phase(void) {
    nr_production_claim claim;nr_actor_source actual;nr_provider_sources source;
    nr_actor_binding actor;nr_hud_request q;nr_hud_status next;uint32_t absent[35],i,failed=0;int allowed,scanned;nr_scalar_field no_fields={0};
    if(!state.enabled || !nr_scheduler_on_observed_phase() || !nr_admitted_thread())return;
    nr_provider_sources_read(&source);nr_provider_actor_read(&actual);
    AcquireSRWLockShared(&lock);actor=owner;q=requested;next=state;ReleaseSRWLockShared(&lock);
    if(!actor.key || !actual.status || !source.account_status || nr_provider_account_now()!=source.steam_id){unready(3);return;}
    if(actor.epoch!=actual.epoch || (uint64_t)(uintptr_t)actor.actor!=actual.actor || next.process_started!=source.process_started || next.steam_id!=source.steam_id || !nr_route_actor_valid(&actor)){unready(3);return;}
    claim.process_started=source.process_started;claim.actor_key=actor.key;claim.actor_epoch=actor.epoch;claim.steam_id=source.steam_id;
    allowed=nr_production_scope_ready(&claim)==NR_APPLIED;scanned=scan(&actor,absent);
    next.ready=(uint32_t)allowed;next.reason=scanned?0:1;
    for(i=0;i<35;i++) {
        int32_t desired;uint64_t address;unsigned char loaded[1024],snapshot[1024];int outcome;
        next.groups[i].ordinary_absent=scanned?absent[i]:0;
        desired=allowed && scanned && absent[i] && q.revision && GetTickCount64()-q.observed_ms<2500?q.effects[i]:0;
        if(desired && (nr_provider_effect_row(desired,&address,loaded)!=NR_APPLIED || memcmp(loaded,policy.groups[i].row,1024)))desired=0;
        if(next.groups[i].effect!=desired) {
            outcome=nr_isolated_remove(&actor,60+i);if(outcome!=NR_APPLIED){next.groups[i].reason=5;failed=1;continue;}
            next.groups[i].effect=0;next.groups[i].count=0;
        }
        if(desired) {
            outcome=nr_isolated_upsert(&actor,60+i,desired,16,&no_fields,0);
            if(outcome!=NR_APPLIED || nr_isolated_snapshot(&actor,60+i,snapshot)!=NR_APPLIED || memcmp(snapshot,policy.groups[i].row,1024)){
                outcome=nr_isolated_remove(&actor,60+i);next.groups[i].reason=5;next.groups[i].count=0;failed=1;
                /* -1 is an unverified retained owned candidate. It differs
                 * from every desired ID, so each later phase retries cleanup
                 * before an upsert, including when the desired ID is zero. */
                next.groups[i].effect=outcome==NR_APPLIED?0:-1;continue;
            }
            next.groups[i].effect=desired;next.groups[i].count=(uint32_t)(desired-policy.groups[i].base);next.groups[i].reason=1;
        } else next.groups[i].reason=next.groups[i].ordinary_absent?0:2;
    }
    if(!failed)next.finished_revision=q.revision;
    AcquireSRWLockExclusive(&lock);next.requested_revision=state.requested_revision;state=next;ReleaseSRWLockExclusive(&lock);
}
