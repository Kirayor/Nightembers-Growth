#define NR_BUILD
#include "native_calls.h"
#include "lineage_capture.h"
#include "effect_profile.inc"
#include "hp_refresh_profile.inc"
#include "source_witness.h"
#include "native_ordinary_route.inc"
#include "native_ordinary.h"
#include "binding_rotation.h"
#include "provider_sources.h"
#include "scheduler.h"
#include "kill_marker.h"
#include "rune_proc.h"
#include <windows.h>
#include <string.h>
#include <math.h>
void nr_production_log_wait(const char *step,int result);

/* Candidate Win64 signatures are derived from the recorded call sites. Their
 * actual graph/lifetime and semantic effects remain live probe requirements.
 * Preparation checks the exact executable but never calls it automatically. */
typedef void (*actor_apply_fn)(void*,int32_t,int32_t);
typedef void (*remove_node_fn)(void*,void*,unsigned char);
typedef void (*item_update_fn)(void*,const void*);
typedef void (*item_rebuild_fn)(void*);
typedef struct private_effect {
    uint64_t actor,epoch;
    int32_t id,source;
    void *node,*original;
    unsigned char *published;
    int occupied,retired,active,reserved[5];
    __declspec(align(16)) unsigned char baseline[NR_PARAM_SIZE],rows[2][NR_PARAM_SIZE];
} private_effect;
static private_effect owned[NR_MAX_ACTORS][NR_ISOLATED_SLOTS_PER_ACTOR];
static nr_actor_binding admitted[NR_MAX_ACTORS];
static nr_route_profile route;
static unsigned char *base;
static int prepared, poisoned;
static __declspec(align(16)) unsigned char retained_rows[4096][NR_PARAM_SIZE];
static uint32_t retained_limit,retained_used;
static int hp_poisoned;
static volatile LONG object_active;
static volatile LONG64 object_constructed,object_destroyed,object_failed;
static unsigned char *active_row(private_effect *p){return p->published?p->published:p->rows[p->active];}
static unsigned char *next_row(private_effect *p,uint32_t fallback) {
    if(!retained_limit)return p->rows[fallback];
    if(retained_used==retained_limit)return NULL;
    return retained_rows[retained_used++];
}

static int safe_copy(void *dest,const void *src,size_t size) {
    __try { memcpy(dest,src,size);return 1; }
    __except(EXCEPTION_EXECUTE_HANDLER) { return 0; }
}
static int actor_index(const nr_actor_binding *a) {
    int i;
    if(!a || !prepared || poisoned || !a->key || !a->epoch || GetCurrentThreadId()!=a->game_thread_id) return -1;
    for(i=0;i<NR_MAX_ACTORS;i++) if(admitted[i].key==a->key && admitted[i].epoch==a->epoch &&
        admitted[i].actor==a->actor && admitted[i].controller==a->controller && admitted[i].container==a->container &&
        admitted[i].game_thread_id==a->game_thread_id) return i;
    return -1;
}
static int graph_matches(const nr_actor_binding *a) {
    uintptr_t header[3];
    return safe_copy(header,a->controller,sizeof(header)) &&
        header[0]==(uintptr_t)(base+route.controller_vtable_rva) &&
        header[1]==(uintptr_t)a->actor && header[2]==(uintptr_t)a->container;
}
NR_API int nr_route_actor_valid(const nr_actor_binding *a) { return actor_index(a)>=0 && graph_matches(a); }
static void *find_node(const nr_actor_binding*,int32_t,int32_t);
static int unique_template(const nr_actor_binding*,int32_t,void*);

/* A recreated effect can reuse the template with a new node and row.
 * Inspect the current list only. Published arena rows live for the whole process. */
static int published_row_absent(const nr_actor_binding *a,const void *row) {
    void *at=NULL,*next,*current;
    if(!row || !safe_copy(&at,(unsigned char*)a->container+8,sizeof(at)))return 0;
    for(unsigned n=0;at && n<4096;n++,at=next){
        if(!safe_copy(&current,at,sizeof(current)) || current==row ||
           !safe_copy(&next,(unsigned char*)at+0x38,sizeof(next)) || at==next)return 0;
    }
    return !at;
}
/* A confirmed empty template after revival can be rebuilt from the rules.
 * A foreign node with the same template must never be adopted. */
/* Rotation may retry every frame. Report a distinct blocker only on change. */
static int report_rotation_wait(const char *stage,int slot,uint64_t epoch) {
    static const char *last_stage;
    static int last_slot;
    static uint64_t last_epoch;
    if(stage!=last_stage || slot!=last_slot || epoch!=last_epoch){
        nr_production_log_wait(stage,slot);
        last_stage=stage;last_slot=slot;last_epoch=epoch;
    }
    return NR_STALE;
}
int nr_route_reconcile_slots(const nr_actor_binding *before,const nr_actor_binding *after,int commit) {
    int index=actor_index(before);uint32_t slot;
    unsigned char absent[NR_ISOLATED_SLOTS_PER_ACTOR]={0};
    void *moved_listener=NULL;
    if(index<0 || !after || !after->key || !after->epoch || after->game_thread_id!=before->game_thread_id ||
       !graph_matches(after))return NR_STALE;
    if(before->container==after->container){
        for(slot=0;slot<NR_ISOLATED_SLOTS_PER_ACTOR;slot++){
            private_effect *p=&owned[index][slot];void *row=NULL;
            if(!p->occupied)continue;
            if(p->retired)return report_rotation_wait("revival_retired_slot",(int)slot,after->epoch);
            if(retained_limit && unique_template(after,p->id,NULL)){absent[slot]=1;continue;}
            if(find_node(after,p->id,p->source)!=p->node || !unique_template(after,p->id,p->node) ||
               !safe_copy(&row,p->node,sizeof(row)) || row!=active_row(p)){
                /* A recreated rune node can keep our exact, never-reused
                 * published row. Rebind only that unique private instance. */
                if(slot==NR_RUNE_PROC_SLOT && p->id==9600206 && p->source==16 && retained_limit && p->published){
                    void *current=find_node(after,p->id,p->source);
                    if(current && unique_template(after,p->id,current) &&
                       safe_copy(&row,current,sizeof(row)) && row==p->published){
                        moved_listener=current;continue;
                    }
                }
                if(!retained_limit || !published_row_absent(after,p->published))return report_rotation_wait("revival_unresolved_row_slot",(int)slot,after->epoch);
                absent[slot]=1;
            }
        }
    }
    if(commit){
        for(slot=0;slot<NR_ISOLATED_SLOTS_PER_ACTOR;slot++){
            private_effect *p=&owned[index][slot];
            if(before->container!=after->container || absent[slot])memset(p,0,sizeof(*p));
            else if(p->occupied){
                if(slot==NR_RUNE_PROC_SLOT && moved_listener)p->node=moved_listener;
                p->actor=after->key;p->epoch=after->epoch;
            }
        }
        admitted[index]=*after;
    }
    return NR_APPLIED;
}
int nr_route_rotate_binding(const nr_actor_binding *before,const nr_actor_binding *after,int commit) {
    int index=actor_index(before);nr_actor_source current;
    if(index<0 || !after || !after->key || !after->epoch || before->actor!=after->actor || before->controller!=after->controller ||
       before->container!=after->container || before->game_thread_id!=after->game_thread_id || !graph_matches(before))return NR_STALE;
    nr_provider_actor_read(&current);
    if(!current.status || current.epoch!=after->epoch || current.actor!=(uint64_t)(uintptr_t)after->actor ||
       current.controller!=(uint64_t)(uintptr_t)after->controller || current.container!=(uint64_t)(uintptr_t)after->container)return NR_STALE;
    return nr_route_reconcile_slots(before,after,commit);
}
int nr_route_replace_binding(const nr_actor_binding *before,const nr_actor_binding *after,int commit) {
    int index=actor_index(before);nr_actor_source current;
    if(index<0 || !after || !retained_limit || before->game_thread_id!=after->game_thread_id)return NR_STALE;
    nr_provider_actor_read(&current);
    if(!current.status || current.epoch!=after->epoch || current.actor!=(uint64_t)(uintptr_t)after->actor ||
       current.controller!=(uint64_t)(uintptr_t)after->controller || current.container!=(uint64_t)(uintptr_t)after->container || !graph_matches(after))return NR_STALE;
    return nr_route_reconcile_slots(before,after,commit);
}
int nr_route_owned_effect_missing(const nr_actor_binding *a,uint32_t slot) {
    int index=actor_index(a);
    if(index<0 || slot>=NR_ISOLATED_SLOTS_PER_ACTOR || !retained_limit || !graph_matches(a))return 0;
    private_effect *p=&owned[index][slot];
    return p->occupied && !p->retired && p->actor==a->key && p->epoch==a->epoch &&
        unique_template(a,p->id,NULL);
}
int nr_route_slot_empty(const nr_actor_binding *a,uint32_t slot){
    int index=actor_index(a);
    return index>=0 && slot<NR_ISOLATED_SLOTS_PER_ACTOR && !owned[index][slot].occupied;
}
static int observed_actor(const nr_actor_binding *a) {
    nr_actor_source actual;
    if(!a || !prepared || poisoned || !nr_scheduler_on_observed_phase() || GetCurrentThreadId()!=a->game_thread_id || !graph_matches(a))return 0;
    nr_provider_actor_read(&actual);
    return actual.status==1 && actual.epoch==a->epoch && actual.actor==(uint64_t)(uintptr_t)a->actor &&
        actual.controller==(uint64_t)(uintptr_t)a->controller && actual.container==(uint64_t)(uintptr_t)a->container;
}
NR_API int nr_route_sandbox_source(const nr_actor_binding *a,int32_t *source) {
    unsigned char bytes[18];uint32_t i;
    static const unsigned char generic[]={0xc7,0x44,0x24,0x60,0x10,0,0,0};
    if(!source || !observed_actor(a) || !retained_limit || !safe_copy(bytes,base+0x3db36e,sizeof(generic)) || memcmp(bytes,generic,sizeof(generic)))return NR_UNSUPPORTED;
    for(i=0;i<sizeof(source_slot_anchors)/sizeof(source_slot_anchors[0]);i++) {
        const uint32_t size=source_slot_anchors[i].size;unsigned char actual[64];
        if(!safe_copy(actual,base+source_slot_anchors[i].rva,size) || memcmp(actual,source_slot_anchors[i].bytes,size))return NR_UNSUPPORTED;
    }
    *source=16;return NR_APPLIED;
}
NR_API int nr_route_template_absent(const nr_actor_binding *a,int32_t id) {
    void *at=NULL,*next=NULL;uint32_t count=0;int32_t actual;
    if(!observed_actor(a) || !safe_copy(&at,(unsigned char*)a->container+8,8))return NR_UNSUPPORTED;
    while(at && count++<4096) {
        if(!safe_copy(&actual,(unsigned char*)at+8,4) || !safe_copy(&next,(unsigned char*)at+0x38,8) || next==at)return NR_STALE;
        if(actual==id)return NR_STALE;at=next;
    }
    return at?NR_STALE:NR_APPLIED;
}
NR_API int nr_route_sandbox_legacy(const nr_actor_binding *a,const int32_t (*ranges)[2],uint32_t range_count,uint32_t *removed) {
    void *at=NULL,*next=NULL,*row=NULL;uint32_t count=0,i;int32_t id;uint64_t loaded;unsigned char baseline[1024];remove_node_fn remove;
    if(!ranges || !removed || !range_count || range_count>512 || !observed_actor(a) ||
       !safe_copy(&at,(unsigned char*)a->container+8,8))return NR_UNSUPPORTED;
    *removed=0;remove=(remove_node_fn)(base+route.rva[NR_REMOVE_NODE]);
    while(at && count++<4096) {
        if(!safe_copy(&id,(unsigned char*)at+8,4) || !safe_copy(&row,at,8) ||
           !safe_copy(&next,(unsigned char*)at+0x38,8) || next==at)return NR_STALE;
        for(i=0;i<range_count;i++)if(ranges[i][0]<=id && id<=ranges[i][1]) {
            /* Compact catalog family: 100 actual rows, listener at +120,
             * pulse at +121. The unallocated +100..119 gap is not owned. */
            int32_t offset=id-ranges[i][0];
            if(ranges[i][1]-ranges[i][0]==121 && offset>=100 && offset<120)continue;
            break;
        }
        if(i<range_count && !nr_native_ordinary_preserve_effect(id)) {
            /* Only C's explicit old IDs, still pointing at their loaded row.
             * Never remove another provider's private replacement by ID alone. */
            if(nr_provider_effect_row(id,&loaded,baseline)!=NR_APPLIED || loaded!=(uint64_t)(uintptr_t)row)return NR_STALE;
            __try {remove(a->container,at,1);} __except(EXCEPTION_EXECUTE_HANDLER){poisoned=1;return NR_UNCERTAIN;}
            {
                void *check=NULL,*following=NULL;uint32_t walked=0;
                if(!safe_copy(&check,(unsigned char*)a->container+8,8)){poisoned=1;return NR_UNCERTAIN;}
                while(check && walked++<4096) {
                    if(check==at || !safe_copy(&following,(unsigned char*)check+0x38,8) || following==check){poisoned=1;return NR_UNCERTAIN;}
                    check=following;
                }
                if(check){poisoned=1;return NR_UNCERTAIN;}
            }
            (*removed)++;if(*removed==8)return NR_PENDING;
        }
        at=next;
    }
    return at?NR_STALE:*removed?NR_PENDING:NR_APPLIED;
}
static uint32_t field_size(uint32_t format) {
    if(format>=NR_F32 && format<=NR_U32)return 4;
    if(format==NR_S16 || format==NR_U16)return 2;
    if(format==NR_S8 || format==NR_U8)return 1;
    return 0;
}
static void *find_node(const nr_actor_binding *a,int32_t id,int32_t source) {
    void *node=NULL,*next=NULL;uint32_t count=0;int32_t nid,ns;
    if(!safe_copy(&node,(unsigned char*)a->container+8,sizeof(node))) return NULL;
    while(node && count++<4096) {
        if(!safe_copy(&nid,(unsigned char*)node+8,4) || !safe_copy(&ns,(unsigned char*)node+0x78,4)) return NULL;
        if(nid==id && ns==source) return node;
        if(!safe_copy(&next,(unsigned char*)node+0x38,sizeof(next)) || next==node) return NULL;
        node=next;
    }
    return NULL;
}
int nr_route_remove_loaded_effect(const nr_actor_binding *a,int32_t id,int32_t source,uint64_t loaded) {
    void *node,*row=NULL;remove_node_fn remove;
    if(!observed_actor(a))return NR_STALE;node=find_node(a,id,source);
    if(!node)return NR_APPLIED;
    if(!unique_template(a,id,node) || !safe_copy(&row,node,8) || row!=(void*)(uintptr_t)loaded)return NR_STALE;
    remove=(remove_node_fn)(base+route.rva[NR_REMOVE_NODE]);
    __try{remove(a->container,node,1);}__except(EXCEPTION_EXECUTE_HANDLER){return NR_UNCERTAIN;}
    return find_node(a,id,source)?NR_UNCERTAIN:NR_APPLIED;
}
static int unique_template(const nr_actor_binding *a,int32_t id,void *expected) {
    void *at=NULL,*next=NULL;uint32_t walked=0,matches=0;int32_t actual;
    if(!safe_copy(&at,(unsigned char*)a->container+8,8))return 0;
    while(at && walked++<4096) {
        if(!safe_copy(&actual,(unsigned char*)at+8,4) || !safe_copy(&next,(unsigned char*)at+0x38,8) || next==at)return 0;
        if(actual==id){if(at!=expected)return 0;matches++;}at=next;
    }
    return !at && matches==(expected?1U:0U);
}
NR_API int nr_route_prepare(void *module_base,const nr_route_profile *profile) {
    IMAGE_DOS_HEADER dos;IMAGE_NT_HEADERS64 nt;uint32_t i;unsigned char bytes[16];
    if(prepared || !module_base || !profile || profile->abi!=NR_ABI || !profile->controller_vtable_rva) return NR_UNSUPPORTED;
    if(!safe_copy(&dos,module_base,sizeof(dos)) || dos.e_magic!=IMAGE_DOS_SIGNATURE || dos.e_lfanew<=0 || dos.e_lfanew>0x100000) return NR_UNSUPPORTED;
    if(!safe_copy(&nt,(unsigned char*)module_base+dos.e_lfanew,sizeof(nt)) || nt.Signature!=IMAGE_NT_SIGNATURE ||
       nt.FileHeader.Machine!=IMAGE_FILE_MACHINE_AMD64 || nt.OptionalHeader.SizeOfImage!=profile->image_size ||
       nt.FileHeader.TimeDateStamp!=profile->pe_timestamp) return NR_UNSUPPORTED;
    for(i=0;i<NR_ROUTE_ENTRIES;i++) {
        if(profile->rva[i]>profile->image_size-16 || !profile->rva[i] ||
           !safe_copy(bytes,(unsigned char*)module_base+profile->rva[i],16) || memcmp(bytes,profile->prefix[i],16)) return NR_UNSUPPORTED;
    }
    route=*profile;base=module_base;prepared=1;return NR_PENDING;
}
NR_API int nr_route_immutable_rows(uint32_t capacity) {
    uint32_t i;if(!prepared || retained_limit || !capacity || capacity>4096)return NR_UNSUPPORTED;
    for(i=0;i<NR_MAX_ACTORS;i++)if(admitted[i].key)return NR_UNSUPPORTED;
    retained_limit=capacity;return NR_APPLIED;
}
NR_API int nr_route_row_usage(uint32_t *used,uint32_t *capacity) {
    if(!used || !capacity)return NR_UNSUPPORTED;*used=retained_used;*capacity=retained_limit;return NR_APPLIED;
}
NR_API int nr_route_admit(const nr_actor_binding *a,uint32_t proofs) {
    int i;
    if(!a || !prepared || poisoned || proofs!=NR_REQUIRED_PROOFS || !a->key || !a->epoch ||
       !a->actor || !a->controller || !a->container || GetCurrentThreadId()!=a->game_thread_id || !graph_matches(a)) return NR_UNSUPPORTED;
    for(i=0;i<NR_MAX_ACTORS;i++) {
        if(admitted[i].key==a->key) return actor_index(a)>=0?NR_APPLIED:NR_STALE;
        if(!admitted[i].key) { admitted[i]=*a;return NR_APPLIED; }
    }
    return NR_FULL;
}
static int status_listener(uint32_t slot,int32_t id,int32_t source) {
    return source==16 && ((slot>=57 && slot<60 && id==9600190+(int32_t)(slot-57)) ||
                          (slot==NR_RUNE_PROC_SLOT && id==9600206));
}
NR_API int nr_isolated_upsert(const nr_actor_binding *a,uint32_t slot,int32_t id,int32_t source,const nr_scalar_field *fields,uint32_t count) {
    int index=actor_index(a);uint32_t i,j,width;void *node=NULL,*param=NULL;private_effect *p;
    unsigned char candidate[NR_PARAM_SIZE],*replacement;actor_apply_fn call;
    if(index<0 || slot>=NR_ISOLATED_SLOTS_PER_ACTOR || id<=0 || !fields || count>NR_FIELD_LIMIT || !graph_matches(a)) return NR_UNSUPPORTED;
    for(i=0;i<count;i++) {
        float real;width=field_size(fields[i].format);
        if(!width || fields[i].offset>NR_PARAM_SIZE-width) return NR_UNSUPPORTED;
        if(fields[i].format==NR_F32) { memcpy(&real,&fields[i].bits,4);if(!isfinite(real))return NR_UNSUPPORTED; }
        for(j=0;j<i;j++) if(fields[i].offset<fields[j].offset+field_size(fields[j].format) && fields[j].offset<fields[i].offset+width) return NR_UNSUPPORTED;
    }
    p=&owned[index][slot];
    if(p->retired) return NR_UNCERTAIN;
    /* Scene resets can remove the listener without replacing the actor. Only
     * forget its bookkeeping after the live list proves the template absent.
     * Published rows remain alive in the retained arena. */
    if((slot==NR_MARKER_SLOT || status_listener(slot,id,source)) &&
       retained_limit && !count && p->occupied &&
       p->actor==a->key && p->epoch==a->epoch && p->id==id && p->source==source &&
       !find_node(a,id,source) && unique_template(a,id,NULL)) {
        memset(p,0,sizeof(*p));
    }
    if(p->occupied) {
        if(p->id!=id || p->source!=source || p->actor!=a->key || p->epoch!=a->epoch) return NR_STALE;
        node=find_node(a,id,source);
        if(node!=p->node || !safe_copy(&param,node,sizeof(param)) || param!=active_row(p) ||
           (retained_limit && !unique_template(a,id,node))) return NR_STALE;
        /* The production arena never reuses a published row. Legacy callers
         * retain the explicit double-buffer reader-lifetime obligation. */
        memcpy(candidate,p->baseline,sizeof(candidate));
        for(i=0;i<count;i++) memcpy(candidate+fields[i].offset,&fields[i].bits,field_size(fields[i].format));
        if(!memcmp(candidate,active_row(p),sizeof(candidate)))return NR_APPLIED;
        replacement=next_row(p,1U-(uint32_t)p->active);if(!replacement)return NR_FULL;
        memcpy(replacement,candidate,sizeof(candidate));
        __try {
            if(InterlockedCompareExchangePointer((void*volatile*)node,replacement,param)!=param) {p->retired=1;poisoned=1;return NR_UNCERTAIN;}
        } __except(EXCEPTION_EXECUTE_HANDLER) {p->retired=1;poisoned=1;return NR_UNCERTAIN;}
        p->active=1-p->active;if(retained_limit)p->published=replacement;
        return nr_isolated_verify(a,slot);
    }
    /* Never adopt another mod's or a native effect already using this source. */
    if(find_node(a,id,source) || (retained_limit && !unique_template(a,id,NULL))) return NR_STALE;
    replacement=next_row(p,0);if(!replacement)return NR_FULL;
    call=(actor_apply_fn)(base+route.rva[NR_ACTOR_APPLY]);
    __try { call(a->actor,id,source); }
    __except(EXCEPTION_EXECUTE_HANDLER) { poisoned=1;return NR_UNCERTAIN; }
    node=find_node(a,id,source);
    if(!node && !count && status_listener(slot,id,source) && nr_route_actor_valid(a) && unique_template(a,id,NULL))return NR_STALE;
    if(!node && count && slot<NR_SLOTS_PER_ACTOR && nr_route_actor_valid(a) && unique_template(a,id,NULL)){
        nr_production_log_wait("effect_slot_not_created",id);return NR_STALE;
    }
    if(!node || !safe_copy(&param,node,sizeof(param)) || !param || !safe_copy(candidate,param,sizeof(candidate))) { poisoned=1;return NR_UNCERTAIN; }
    p->actor=a->key;p->epoch=a->epoch;p->id=id;p->source=source;p->node=node;p->original=param;
    memcpy(p->baseline,candidate,sizeof(candidate));
    for(i=0;i<count;i++) memcpy(candidate+fields[i].offset,&fields[i].bits,field_size(fields[i].format));
    p->active=0;memcpy(replacement,candidate,sizeof(candidate));p->occupied=1;p->published=retained_limit?replacement:NULL;
    __try {
        if(InterlockedCompareExchangePointer((void*volatile*)node,replacement,param)!=param) { p->retired=1;poisoned=1;return NR_UNCERTAIN; }
    } __except(EXCEPTION_EXECUTE_HANDLER) { p->retired=1;poisoned=1;return NR_UNCERTAIN; }
    return nr_isolated_verify(a,slot);
}
int nr_route_pulse(const nr_actor_binding *a,int32_t id,int32_t source) {
    actor_apply_fn call;
    if(actor_index(a)<0 || !graph_matches(a) || !nr_admitted_thread() || !nr_scheduler_on_observed_phase() || id<=0 || source!=16)return NR_UNSUPPORTED;
    call=(actor_apply_fn)(base+route.rva[NR_ACTOR_APPLY]);
    __try {call(a->actor,id,source);} __except(EXCEPTION_EXECUTE_HANDLER){return NR_UNCERTAIN;}
    return NR_APPLIED;
}
NR_API int nr_isolated_verify(const nr_actor_binding *a,uint32_t slot) {
    int index=actor_index(a);void *node,*param=NULL;private_effect *p;
    if(index<0 || slot>=NR_ISOLATED_SLOTS_PER_ACTOR || !graph_matches(a)) return NR_UNSUPPORTED;
    p=&owned[index][slot];
    if(!p->occupied) return NR_STALE;
    node=find_node(a,p->id,p->source);
    if(node!=p->node || !safe_copy(&param,node,sizeof(param)) || param!=active_row(p) ||
       (retained_limit && !unique_template(a,p->id,p->node))) return NR_STALE;
    return NR_APPLIED; /* verifies only isolated native node + row; damage still live-tested */
}
NR_API int nr_isolated_snapshot(const nr_actor_binding *a,uint32_t slot,unsigned char out[NR_PARAM_SIZE]) {
    int index=actor_index(a);
    if(!out || index<0 || nr_isolated_verify(a,slot)!=NR_APPLIED)return NR_STALE;
    return safe_copy(out,active_row(&owned[index][slot]),NR_PARAM_SIZE)?NR_APPLIED:NR_STALE;
}
int nr_isolated_node_identity(const nr_actor_binding *a,uint32_t slot,uint64_t *node,uint64_t *row) {
    int index=actor_index(a);
    if(!node || !row || index<0 || nr_isolated_verify(a,slot)!=NR_APPLIED)return NR_STALE;
    *node=(uint64_t)(uintptr_t)owned[index][slot].node;*row=(uint64_t)(uintptr_t)active_row(&owned[index][slot]);return NR_APPLIED;
}
NR_API int nr_effect_consumers_ready(const nr_actor_binding *a) {
    uint32_t i;int valid=1;
    if(!nr_route_actor_valid(a) || route.image_size!=expected_effect_profile.image_size || route.pe_timestamp!=expected_effect_profile.pe_timestamp)return NR_UNSUPPORTED;
    if(nr_hook_effects_valid(base))return NR_APPLIED;
    __try {
        for(i=7;i<11;i++) {
            const nr_lineage_site *s=&expected_effect_profile.sites[i];
            if(memcmp(base+s->entry_rva,s->entry_prefix,s->entry_size) || memcmp(base+s->return_rva,s->return_prefix,s->return_size))valid=0;
        }
        for(i=0;i<sizeof(effect_anchors)/sizeof(effect_anchors[0]);i++)if(memcmp(base+effect_anchors[i].rva,effect_anchors[i].bytes,effect_anchors[i].size))valid=0;
    } __except(EXCEPTION_EXECUTE_HANDLER){valid=0;}
    return valid?NR_APPLIED:NR_UNSUPPORTED;
}
NR_API int nr_isolated_consumption(const nr_actor_binding *a,uint32_t slot,nr_effect_consumption *out) {
    typedef float (*hp_fn)(void*,unsigned char,unsigned char);
    typedef float (*physical_fn)(void*);
    float hp_node,physical,aggregate;int index=actor_index(a);private_effect *p;
    void *modules=NULL,*module=NULL,*again=NULL;int32_t health[2],later[2];
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;
    if(index<0 || nr_effect_consumers_ready(a)!=NR_APPLIED)return NR_UNSUPPORTED;
    if(nr_isolated_verify(a,slot)!=NR_APPLIED)return NR_STALE;p=&owned[index][slot];
    __try {
        hp_node=((hp_fn)(base+0x510310))(p->node,0,0);
        physical=((physical_fn)(base+0x510750))(p->node);
        aggregate=((hp_fn)(base+0x50c1b0))(a->container,0,0);
    } __except(EXCEPTION_EXECUTE_HANDLER){poisoned=1;return NR_UNCERTAIN;}
    if(!isfinite(hp_node) || !isfinite(physical) || !isfinite(aggregate) || nr_isolated_verify(a,slot)!=NR_APPLIED)return NR_STALE;
    memcpy(&out->hp_node_bits,&hp_node,4);memcpy(&out->physical_node_bits,&physical,4);memcpy(&out->hp_aggregate_bits,&aggregate,4);
    if(safe_copy(&modules,(unsigned char*)a->actor+0x1b8,8) && modules && safe_copy(&module,modules,8) && module &&
       safe_copy(health,(unsigned char*)module+0x140,8) && health[0]>=0 && health[1]>0 && health[0]<=health[1] &&
       safe_copy(later,(unsigned char*)module+0x140,8) && !memcmp(health,later,8) &&
       safe_copy(&again,(unsigned char*)a->actor+0x1b8,8) && again==modules && safe_copy(&again,modules,8) && again==module) {
        out->hp=health[0];out->max_hp=health[1];out->hp_status=1;
    }
    return NR_APPLIED;
}
NR_API int nr_isolated_attack_consumption(const nr_actor_binding *a,uint32_t slot,uint32_t bits[5]) {
    typedef float (*get_fn)(void*);
    static const uint32_t rvas[5]={0x510750,0x5102e0,0x50ffd0,0x510a40,0x50ff50};
    static const unsigned char simple[3][18]={
        {0x48,0x8b,0x01,0x48,0x85,0xc0,0x74,0x06,0xf3,0x0f,0x10,0x40,0x3c,0xc3,0x0f,0x57,0xc0,0xc3},
        {0x48,0x8b,0x01,0x48,0x85,0xc0,0x74,0x06,0xf3,0x0f,0x10,0x40,0x40,0xc3,0x0f,0x57,0xc0,0xc3},
        {0x48,0x8b,0x01,0x48,0x85,0xc0,0x74,0x06,0xf3,0x0f,0x10,0x40,0x44,0xc3,0x0f,0x57,0xc0,0xc3}};
    static const unsigned char dark[21]={0x48,0x8b,0x01,0x48,0x85,0xc0,0x74,0x09,0xf3,0x0f,0x10,0x80,0xdc,0x01,0,0,0xc3,0x0f,0x57,0xc0,0xc3};
    uint32_t i;float value;int index=actor_index(a);
    if(!bits || index<0)return NR_UNSUPPORTED;
    if(!nr_route_actor_valid(a) || route.image_size!=expected_effect_profile.image_size ||
       route.pe_timestamp!=expected_effect_profile.pe_timestamp){
        nr_production_log_wait("attack_actor_or_profile_invalid",(int)slot);return NR_UNSUPPORTED;
    }
    if(!nr_attack_leaf_valid(base)){
        nr_production_log_wait("attack_physical_reader_invalid",(int)slot);return NR_UNSUPPORTED;
    }
    if(nr_isolated_verify(a,slot)!=NR_APPLIED){nr_production_log_wait("attack_row_unavailable",(int)slot);return NR_UNSUPPORTED;}
    __try {
        for(i=1;i<4;i++)if(memcmp(base+rvas[i],simple[i-1],18)){nr_production_log_wait("attack_element_reader_invalid",(int)i);return NR_UNSUPPORTED;}
        if(memcmp(base+rvas[4],dark,sizeof(dark))){nr_production_log_wait("attack_element_reader_invalid",4);return NR_UNSUPPORTED;}
        for(i=0;i<5;i++) {
            value=((get_fn)(base+rvas[i]))(owned[index][slot].node);
            if(!isfinite(value))return NR_STALE;memcpy(bits+i,&value,4);
        }
    } __except(EXCEPTION_EXECUTE_HANDLER){poisoned=1;return NR_UNCERTAIN;}
    return nr_isolated_verify(a,slot);
}
static int hp_module(const nr_actor_binding *a,void **out) {
    void *modules=NULL,*module=NULL,*owner=NULL,*vtable=NULL,*again=NULL,*methods[5];uint32_t i;
    if(!nr_route_actor_valid(a) || !safe_copy(&modules,(unsigned char*)a->actor+0x1b8,8) || !modules ||
       !safe_copy(&module,modules,8) || !module || !safe_copy(&owner,(unsigned char*)module+8,8) || owner!=a->actor ||
       !safe_copy(&vtable,module,8) || vtable!=base+0x2c10b88 || !safe_copy(&again,modules,8) || again!=module)return 0;
    if(!safe_copy(methods,vtable,sizeof(methods)))return 0;
    for(i=0;i<5;i++)if(methods[i]!=base+hp_module_methods[i])return 0;
    *out=module;return 1;
}
static int scaled_integer(int32_t original,float rate,int32_t *out) {
    float product=(float)original*rate;
    if(!isfinite(rate) || !isfinite(product) || product<0 || product>=2147483648.0f)return 0;
    *out=(int32_t)product;return 1;
}
NR_API int nr_hp_refresh_preflight(const nr_actor_binding *a,nr_hp_refresh_result *out) {
    typedef float (*aggregate_fn)(void*,unsigned char);
    typedef float (*hp_fn)(void*,unsigned char,unsigned char);
    uint32_t i;void *module=NULL,*again=NULL;int32_t values[10],later[10],extra[2],check[2],fp[2],stamina[2],maximum;float hp;
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;
    if(hp_poisoned || nr_effect_consumers_ready(a)!=NR_APPLIED || !hp_module(a,&module))return NR_UNSUPPORTED;
    __try {
        for(i=0;i<sizeof(hp_refresh_anchors)/sizeof(hp_refresh_anchors[0]);i++)
            if(memcmp(base+hp_refresh_anchors[i].rva,hp_refresh_anchors[i].bytes,hp_refresh_anchors[i].size) &&
           !nr_source_matches(base,hp_refresh_anchors[i].rva,hp_refresh_anchors[i].bytes,hp_refresh_anchors[i].size))return NR_UNSUPPORTED;
    } __except(EXCEPTION_EXECUTE_HANDLER){return NR_UNSUPPORTED;}
    if(!safe_copy(values,(unsigned char*)module+0x140,sizeof(values)) || !safe_copy(extra,(unsigned char*)module+0x17c,sizeof(extra)) ||
       values[0]<=0 || values[1]<values[0] || values[3]<=0 || values[4]<0 || values[5]<values[4] || values[6]<0 ||
       values[7]<0 || values[8]<values[7] || values[9]<=0)return NR_STALE;
    __try {
        hp=((hp_fn)(base+0x50c1b0))(a->container,0,0);
        for(i=0;i<2;i++) {
            if(!scaled_integer(values[6],((aggregate_fn)(base+0x50c230))(a->container,(unsigned char)i),&fp[i]) ||
               !scaled_integer(values[9],((aggregate_fn)(base+0x50c2a0))(a->container,(unsigned char)i),&stamina[i]))return NR_UNSUPPORTED;
        }
    } __except(EXCEPTION_EXECUTE_HANDLER){hp_poisoned=1;return NR_UNCERTAIN;}
    if(!scaled_integer(values[3],hp,&maximum))return NR_UNSUPPORTED;
    if(fp[0]!=values[5] || fp[1]!=extra[0] || stamina[0]!=values[8] || stamina[1]!=extra[1])return NR_STALE;
    if(!safe_copy(later,(unsigned char*)module+0x140,sizeof(later)) || memcmp(values,later,sizeof(values)) ||
       !safe_copy(check,(unsigned char*)module+0x17c,sizeof(check)) || memcmp(extra,check,sizeof(extra)) || !hp_module(a,&again) || again!=module)return NR_STALE;
    out->base_hp=values[3];out->hp=out->hp_before=values[0];out->max_hp=out->max_hp_before=values[1];
    out->expected_max_hp=maximum<1?1:maximum>0x7ffff?0x7ffff:maximum;memcpy(&out->aggregate_bits,&hp,4);return NR_APPLIED;
}
NR_API int nr_hp_refresh_clamped(const nr_actor_binding *a,nr_hp_refresh_result *out) {
    typedef void (*refresh_fn)(void*,unsigned char);
    nr_hp_refresh_result before,after;void *module=NULL,*again=NULL;int32_t resources[6],later[6],extra[2],check[2];int status;
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;
    status=nr_hp_refresh_preflight(a,&before);if(status!=NR_APPLIED)return status;
    if(!hp_module(a,&module) || !safe_copy(resources,(unsigned char*)module+0x150,sizeof(resources)) || !safe_copy(extra,(unsigned char*)module+0x17c,sizeof(extra)))return NR_STALE;
    __try {((refresh_fn)(base+0x428bf0))(module,0);}
    __except(EXCEPTION_EXECUTE_HANDLER){hp_poisoned=1;return NR_UNCERTAIN;}
    if(nr_hp_refresh_preflight(a,&after)!=NR_APPLIED || !hp_module(a,&again) || again!=module || after.base_hp!=before.base_hp || after.max_hp!=before.expected_max_hp ||
       after.hp!=(before.hp<before.expected_max_hp?before.hp:before.expected_max_hp) ||
       !safe_copy(later,(unsigned char*)module+0x150,sizeof(later)) || memcmp(resources,later,sizeof(resources)) ||
       !safe_copy(check,(unsigned char*)module+0x17c,sizeof(check)) || memcmp(extra,check,sizeof(extra))) {hp_poisoned=1;return NR_UNCERTAIN;}
    *out=after;out->hp_before=before.hp;out->max_hp_before=before.max_hp;return NR_APPLIED;
}
NR_API int nr_resources_preflight(const nr_actor_binding *a,nr_resource_refresh_result *out) {
    typedef float (*hp_fn)(void*,unsigned char,unsigned char);typedef float (*aggregate_fn)(void*,unsigned char);
    void *module=NULL,*again=NULL;int32_t values[10],later[10],extra[2],check[2],expected;float rates[3],secondary[2];uint32_t i;
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;
    if(hp_poisoned){nr_production_log_wait("resource_preflight_poisoned",1);return NR_UNSUPPORTED;}
    if(nr_effect_consumers_ready(a)!=NR_APPLIED){nr_production_log_wait("resource_preflight_consumers",1);return NR_UNSUPPORTED;}
    if(!hp_module(a,&module)){nr_production_log_wait("resource_preflight_module",1);return NR_UNSUPPORTED;}
    __try {for(i=0;i<sizeof(hp_refresh_anchors)/sizeof(hp_refresh_anchors[0]);i++)
        if(memcmp(base+hp_refresh_anchors[i].rva,hp_refresh_anchors[i].bytes,hp_refresh_anchors[i].size) &&
           !nr_source_matches(base,hp_refresh_anchors[i].rva,hp_refresh_anchors[i].bytes,hp_refresh_anchors[i].size)){
            static LONG logged_anchor=0;
            if(InterlockedCompareExchange(&logged_anchor,1,0)==0)nr_production_log_wait("resource_preflight_anchor",(int)i);
            return NR_UNSUPPORTED;
        }
    } __except(EXCEPTION_EXECUTE_HANDLER){static LONG logged_exception=0;if(InterlockedCompareExchange(&logged_exception,1,0)==0)nr_production_log_wait("resource_preflight_anchor_exception",1);return NR_UNSUPPORTED;}
    if(!safe_copy(values,(unsigned char*)module+0x140,sizeof(values)) || !safe_copy(extra,(unsigned char*)module+0x17c,sizeof(extra)) ||
       values[0]<=0 || values[1]<values[0] || values[3]<=0 || values[4]<0 || values[5]<values[4] || values[6]<0 ||
       values[7]<-100 || values[8]<values[7] || values[9]<=0)return NR_STALE;
    __try {
        rates[0]=((hp_fn)(base+0x50c1b0))(a->container,0,0);
        rates[1]=((aggregate_fn)(base+0x50c230))(a->container,0);rates[2]=((aggregate_fn)(base+0x50c2a0))(a->container,0);
        secondary[0]=((aggregate_fn)(base+0x50c230))(a->container,1);secondary[1]=((aggregate_fn)(base+0x50c2a0))(a->container,1);
    } __except(EXCEPTION_EXECUTE_HANDLER){hp_poisoned=1;return NR_UNCERTAIN;}
    for(i=0;i<3;i++) {
        out->current[i]=out->before_current[i]=values[i?i==1?4:7:0];
        out->maximum[i]=out->before_maximum[i]=values[i?i==1?5:8:1];out->base_value[i]=values[i?i==1?6:9:3];
        if(!scaled_integer(out->base_value[i],rates[i],&expected)){
            static LONG logged_primary=0;
            if(InterlockedCompareExchange(&logged_primary,1,0)==0)nr_production_log_wait("resource_preflight_primary_scale",(int)i);
            return NR_UNSUPPORTED;
        }
        out->expected[i]=i?expected:expected<1?1:expected>0x7ffff?0x7ffff:expected;
        memcpy(&out->aggregate_bits[i],&rates[i],4);
    }
    for(i=0;i<2;i++){out->secondary[i]=extra[i];if(!scaled_integer(out->base_value[i+1],secondary[i],&out->expected_secondary[i])){
        static LONG logged_secondary=0;
        if(InterlockedCompareExchange(&logged_secondary,1,0)==0)nr_production_log_wait("resource_preflight_secondary_scale",(int)i);
        return NR_UNSUPPORTED;
    }}
    if(!safe_copy(later,(unsigned char*)module+0x140,sizeof(later)) || memcmp(values,later,sizeof(values)) ||
       !safe_copy(check,(unsigned char*)module+0x17c,sizeof(check)) || memcmp(extra,check,sizeof(extra)) || !hp_module(a,&again) || again!=module)return NR_STALE;
    return NR_APPLIED;
}
NR_API int nr_resources_refresh_clamped(const nr_actor_binding *a,nr_resource_refresh_result *out) {
    typedef void (*refresh_fn)(void*,unsigned char);nr_resource_refresh_result before,after;void *module=NULL,*again=NULL;uint32_t i;int status;
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));status=nr_resources_preflight(a,&before);if(status!=NR_APPLIED)return status;
    if(!hp_module(a,&module))return NR_STALE;
    __try {((refresh_fn)(base+0x428bf0))(module,0);} __except(EXCEPTION_EXECUTE_HANDLER){hp_poisoned=1;return NR_UNCERTAIN;}
    if(nr_resources_preflight(a,&after)!=NR_APPLIED || !hp_module(a,&again) || again!=module){hp_poisoned=1;return NR_UNCERTAIN;}
    for(i=0;i<3;i++)if(after.base_value[i]!=before.base_value[i] || after.maximum[i]!=before.expected[i] ||
        after.current[i]!=(before.current[i]<before.expected[i]?before.current[i]:before.expected[i])){hp_poisoned=1;return NR_UNCERTAIN;}
    for(i=0;i<2;i++)if(after.secondary[i]!=before.expected_secondary[i]){hp_poisoned=1;return NR_UNCERTAIN;}
    *out=after;memcpy(out->before_current,before.current,sizeof(before.current));memcpy(out->before_maximum,before.maximum,sizeof(before.maximum));return NR_APPLIED;
}
NR_API int nr_hp_template_ready(const nr_actor_binding *a,int32_t id) {
    const uint32_t offsets[3]={20,24,56};unsigned char row[1024];uint64_t address;uint32_t i,bits;nr_hp_refresh_result state;
    if(nr_hp_refresh_preflight(a,&state)!=NR_APPLIED || nr_provider_effect_row(id,&address,row)!=NR_APPLIED)return NR_UNSUPPORTED;
    for(i=0;i<3;i++) {
        memcpy(&bits,row+offsets[i],4);if(bits!=0x3f800000)return NR_UNSUPPORTED;
    }
    return (row[0x160]&0x40)?NR_UNSUPPORTED:NR_APPLIED;
}
NR_API int nr_effect_weapon_slot_source(const nr_actor_binding *a,uint32_t slot,int32_t *source) {
    uint32_t i,count;int32_t actual;void *method=NULL;
    if(!source || slot>=6 || !nr_route_actor_valid(a) || route.image_size!=0x7c5d600 || route.pe_timestamp!=0x69e0dc2a ||
       !safe_copy(&count,(unsigned char*)a->controller+0x20,4) || count!=6 ||
       !safe_copy(&method,base+route.controller_vtable_rva+0x70,8) || method!=base+0x50ebd0)return NR_UNSUPPORTED;
    __try {
        for(i=0;i<sizeof(source_slot_anchors)/sizeof(source_slot_anchors[0]);i++)
            if(memcmp(base+source_slot_anchors[i].rva,source_slot_anchors[i].bytes,source_slot_anchors[i].size))return NR_UNSUPPORTED;
    } __except(EXCEPTION_EXECUTE_HANDLER){return NR_UNSUPPORTED;}
    if(!safe_copy(&actual,base+0x2c1b7a8+slot*4,4))return NR_STALE;
    *source=actual;return NR_APPLIED;
}
NR_API int nr_isolated_remove(const nr_actor_binding *a,uint32_t slot) {
    int index=actor_index(a);private_effect *p;void *node,*param=NULL;remove_node_fn call;
    if(index<0 || slot>=NR_ISOLATED_SLOTS_PER_ACTOR || !graph_matches(a)) return NR_UNSUPPORTED;
    p=&owned[index][slot];if(!p->occupied) return NR_APPLIED;
    node=find_node(a,p->id,p->source);
    if(!node && !p->retired && retained_limit && p->actor==a->key && p->epoch==a->epoch &&
       status_listener(slot,p->id,p->source) && unique_template(a,p->id,NULL)) {
        memset(p,0,sizeof(*p));return NR_APPLIED;
    }
    if(node!=p->node || !safe_copy(&param,node,sizeof(param)) || param!=active_row(p)) return NR_STALE;
    call=(remove_node_fn)(base+route.rva[NR_REMOVE_NODE]);
    __try { call(a->container,node,1); }
    __except(EXCEPTION_EXECUTE_HANDLER) { p->retired=1;poisoned=1;return NR_UNCERTAIN; }
    if(find_node(a,p->id,p->source)) { p->retired=1;poisoned=1;return NR_UNCERTAIN; }
    /* Retain backing row for module lifetime. Reuse after the native graph's
     * confirmed removal is permitted; no allocation grows with kills. */
    p->occupied=0;return NR_APPLIED;
}
NR_API int nr_attachment_snapshot(const nr_actor_binding *a,void *proxy,void *item,uint32_t handle,uint32_t definition,int32_t attach[3]) {
    void *target=NULL;uint32_t header[2];
    if(actor_index(a)<0 || !proxy || !item || !attach || !graph_matches(a))return NR_UNSUPPORTED;
    if(!safe_copy(&target,(unsigned char*)proxy+8,8) || target!=item ||
       !safe_copy(header,(unsigned char*)item+8,8) || header[0]!=handle || header[1]!=definition ||
       !safe_copy(attach,(unsigned char*)item+0x20,12))return NR_STALE;
    return NR_APPLIED;
}
NR_API int nr_attachment_candidate(const nr_actor_binding *a,void *proxy,void *item,uint32_t handle,uint32_t definition,
                                  const int32_t before[3],const int32_t after[3]) {
    void *target=NULL;uint32_t header[2];int32_t actual[3];unsigned char payload[72];item_update_fn update;item_rebuild_fn rebuild;
    if(actor_index(a)<0 || !proxy || !item || !before || !after || !graph_matches(a)) return NR_UNSUPPORTED;
    if(!safe_copy(&target,(unsigned char*)proxy+8,8) || target!=item ||
       !safe_copy(header,(unsigned char*)item+8,sizeof(header)) || header[0]!=handle || header[1]!=definition ||
       !safe_copy(actual,(unsigned char*)item+0x20,sizeof(actual)) || memcmp(actual,before,sizeof(actual)) ||
       !safe_copy(payload,(unsigned char*)item+0x18,sizeof(payload))) return NR_STALE;
    memcpy(payload+8,after,sizeof(actual));
    update=(item_update_fn)(base+route.rva[NR_ITEM_UPDATE]);rebuild=(item_rebuild_fn)(base+route.rva[NR_ITEM_REBUILD]);
    __try { update(proxy,payload);rebuild(item); }
    __except(EXCEPTION_EXECUTE_HANDLER) { poisoned=1;return NR_UNCERTAIN; }
    if(!safe_copy(header,(unsigned char*)item+8,sizeof(header)) || header[0]!=handle || header[1]!=definition ||
       !safe_copy(actual,(unsigned char*)item+0x20,sizeof(actual)) || memcmp(actual,after,sizeof(actual))) { poisoned=1;return NR_UNCERTAIN; }
    return NR_PENDING; /* cache changed; host must verify actor application separately */
}
static int object_profile(void) {
    static const unsigned char ctor[]={0x48,0x89,0x4c,0x24,0x08,0x53,0x48,0x83,0xec,0x20,0x48,0x8b,0xd9,0x45,0x33,0xc0,0xe8,0xfb,0xef,0xff,0xff,0x90,0x48,0x8b,0xc3,0x48,0x83,0xc4,0x20,0x5b,0xc3};
    static const unsigned char init[]={0x40,0x53,0x48,0x83,0xec,0x20,0x8b,0x02,0x41,0xb9,0xff,0xff,0xff,0xff,0x89,0x01,0x48,0x8b,0xd9,0x44,0x89,0x49,0x10,0x48,0xc7,0x41,0x08,0,0,0,0};
    static const unsigned char dtor[]={0x48,0x89,0x4c,0x24,0x08,0x48,0x83,0xec,0x28,0x48,0x83,0xc4,0x28,0xe9,0x2e,0xf0,0xff,0xff};
    unsigned char bytes[32];
    if(!prepared || route.image_size!=0x7c5d600 || route.pe_timestamp!=0x69e0dc2a)return 0;
    return safe_copy(bytes,base+0x6a1d70,sizeof(ctor)) && !memcmp(bytes,ctor,sizeof(ctor)) &&
           safe_copy(bytes,base+0x6a0d80,sizeof(init)) && !memcmp(bytes,init,sizeof(init)) &&
           safe_copy(bytes,base+0x6a1d90,sizeof(dtor)) && !memcmp(bytes,dtor,sizeof(dtor)) &&
           safe_copy(bytes,base+0x6a0dd0,3) && !memcmp(bytes,"\xc2\0\0",3);
}
static int owned_object(const nr_actor_binding *a,void *item,uint32_t handle,uint32_t definition,
                        const int32_t before[3],const int32_t after[3],int32_t snapshot[3]) {
    typedef void *(*construct_fn)(void*,const uint32_t*);typedef void (*destroy_fn)(void*);
    __declspec(align(16)) unsigned char object[32]={0};void *result=NULL;uint32_t header[2];int status=NR_UNSUPPORTED,constructed=0;
    if(actor_index(a)<0 || !graph_matches(a) || !item || !handle || ((handle>>28)&7) || !object_profile())return NR_UNSUPPORTED;
    if(!safe_copy(header,(unsigned char*)item+8,8) || header[0]!=handle || header[1]!=definition)return NR_STALE;
    __try {
        __try {
            result=((construct_fn)(base+0x6a1d70))(object,&handle);
            if(result!=object){poisoned=1;InterlockedIncrement64(&object_failed);status=NR_UNCERTAIN;}
            else {
                constructed=1;InterlockedIncrement(&object_active);InterlockedIncrement64(&object_constructed);
                status=snapshot?nr_attachment_snapshot(a,object,item,handle,definition,snapshot):
                                nr_attachment_candidate(a,object,item,handle,definition,before,after);
            }
        } __finally {
            if(constructed){((destroy_fn)(base+0x6a1d90))(object);InterlockedIncrement64(&object_destroyed);InterlockedDecrement(&object_active);}
            SecureZeroMemory(object,sizeof(object));
        }
    } __except(EXCEPTION_EXECUTE_HANDLER) {poisoned=1;InterlockedIncrement64(&object_failed);status=NR_UNCERTAIN;}
    return status;
}
NR_API int nr_attachment_snapshot_owned(const nr_actor_binding *a,void *item,uint32_t handle,uint32_t definition,int32_t out[3]) {
    if(!out)return NR_UNSUPPORTED;return owned_object(a,item,handle,definition,NULL,NULL,out);
}
NR_API int nr_attachment_candidate_owned(const nr_actor_binding *a,void *item,uint32_t handle,uint32_t definition,const int32_t before[3],const int32_t after[3]) {
    if(!before || !after)return NR_UNSUPPORTED;return owned_object(a,item,handle,definition,before,after,NULL);
}
NR_API int nr_attachment_identity_cache(const nr_actor_binding *a,void *item,uint32_t handle,
    uint32_t definition,const int32_t expected[3]) {
    unsigned char raw[0x108],again[0x108];uint64_t vtable;uint32_t header[2];
    if(!expected || actor_index(a)<0 || !graph_matches(a) || !object_profile())return NR_UNSUPPORTED;
    if(!safe_copy(raw,item,sizeof(raw)) || !safe_copy(again,item,sizeof(again)) || memcmp(raw,again,sizeof(raw)))return NR_STALE;
    memcpy(&vtable,raw,8);memcpy(header,raw+8,8);
    if(vtable!=(uint64_t)(uintptr_t)(base+0x2c32488) || header[0]!=handle || header[1]!=definition ||
       memcmp(raw+0x20,expected,12) || raw[0xf0] || raw[0xf1]>18)return NR_STALE;
    return NR_APPLIED;
}
static int native_ordinary_route_ready(void) {
    uint32_t i,j,k;unsigned char actual[64],expected[64];
    for(i=0;i<sizeof(native_ordinary_route_anchors)/sizeof(native_ordinary_route_anchors[0]);i++) {
        uint32_t rva=native_ordinary_route_anchors[i].rva,size=native_ordinary_route_anchors[i].size;
        memcpy(expected,native_ordinary_route_anchors[i].bytes,size);
        for(j=0;j<sizeof(native_ordinary_route_relocations)/sizeof(native_ordinary_route_relocations[0]);j++) {
            uint64_t relocated=(uint64_t)(uintptr_t)(base+native_ordinary_route_relocations[j].target);
            for(k=0;k<8;k++)if(native_ordinary_route_relocations[j].rva+k>=rva && native_ordinary_route_relocations[j].rva+k<rva+size)
                expected[native_ordinary_route_relocations[j].rva+k-rva]=(unsigned char)(relocated>>(8*k));
        }
        if(!safe_copy(actual,base+rva,size) || memcmp(actual,expected,size))return 0;
    }
    return 1;
}
NR_API int nr_attachment_native_cache(const nr_actor_binding *a,void *item,uint32_t handle,
    uint32_t definition,const int32_t expected[3],nr_attachment_cache_result *out) {
    __declspec(align(16)) unsigned char raw[0x108],rebuilt[0x108],again[0x108];uint64_t vtable;uint32_t header[2];
    if(!expected || !out || actor_index(a)<0 || !graph_matches(a) || !object_profile())return NR_UNSUPPORTED;
    memset(out,0,sizeof(*out));out->abi=1;
    if(!native_ordinary_route_ready())return NR_UNSUPPORTED;
    if(route.rva[NR_ITEM_REBUILD]!=0x6a2e10 || !safe_copy(raw,item,sizeof(raw)))return NR_UNSUPPORTED;
    memcpy(&vtable,raw,8);memcpy(header,raw+8,8);
    if(vtable!=(uint64_t)(uintptr_t)(base+0x2c32488) || header[0]!=handle || header[1]!=definition ||
       memcmp(raw+0x20,expected,12) || raw[0xf0]>18 || raw[0xf1]>18)return NR_STALE;
    memcpy(rebuilt,raw,sizeof(raw));
    __try {((item_rebuild_fn)(base+route.rva[NR_ITEM_REBUILD]))(rebuilt);}
    __except(EXCEPTION_EXECUTE_HANDLER){poisoned=1;return NR_UNCERTAIN;}
    if(!safe_copy(again,item,sizeof(again)) || memcmp(raw,again,sizeof(raw)) ||
       memcmp(raw+0x60,rebuilt+0x60,0xa4) || !nr_route_actor_valid(a))return NR_STALE;
    out->passive_count=raw[0xf0];out->hit_count=raw[0xf1];
    memcpy(out->passive,raw+0x60,72);memcpy(out->hit,raw+0xa8,72);memcpy(out->flags,raw+0xf2,18);
    return NR_APPLIED;
}
static int attachment_controller(const nr_actor_binding *a,uint32_t handles[6],unsigned char flags[6],void **array,void **bits) {
    uint32_t count,i;uint64_t method;const uint32_t offsets[]={0x30,0x38,0x60,0x68,0x70};
    const uint32_t rvas[]={0x512660,0x512e90,0x512990,0x512860,0x50ebd0};
    if(!a || !nr_route_actor_valid(a) || !safe_copy(&count,(unsigned char*)a->controller+0x20,4) || count!=6 ||
       !safe_copy(array,(unsigned char*)a->controller+0x18,8) || !safe_copy(bits,(unsigned char*)a->controller+0x30,8) || !*array || !*bits)return 0;
    for(i=0;i<5;i++)if(!safe_copy(&method,base+route.controller_vtable_rva+offsets[i],8) || method!=(uint64_t)(uintptr_t)(base+rvas[i]))return 0;
    if(!native_ordinary_route_ready())return 0;
    return safe_copy(handles,*array,24) && safe_copy(flags,*bits,6);
}
/* The native slot remover either selects by ID or additionally filters by
 * source and save category. If the query is not known to select the latter,
 * protect every foreign matching node, including a second weapon's copy. */
static const char *attachment_node_conflict(int source_filtered, int32_t id, int32_t source,
                                           int own_slot, const void *row) {
    unsigned char baseline[1024];
    uint64_t published;
    if(source_filtered) {
        uint16_t category;
        if(!own_slot && source>=-6 && source<=15)return NULL;
        if(!row)return NULL;
        if(!safe_copy(&category,(const unsigned char*)row+0x13e,sizeof(category)))
            return "upgrade_old_effect_row_unreadable";
        if(category!=10)return NULL;
    }
    if(!own_slot)return "upgrade_old_effect_foreign_source";
    if(!row || nr_provider_effect_row(id,&published,baseline)!=NR_APPLIED || published!=(uintptr_t)row)
        return "upgrade_old_effect_row_unverified";
    return NULL;
}

static const char *attachment_remove_conflict(const nr_actor_binding *a,void *item,uint32_t handle,
                                             const nr_attachment_slot_refresh *state) {
    unsigned char raw[0x108],again[0x108];
    int32_t sources[6];
    int source_filtered=0,have_sources=0,selected=0;
    uint32_t walked=0;
    void *node=NULL;
    if(!safe_copy(raw,item,sizeof(raw)) || !safe_copy(again,item,sizeof(again)) || memcmp(raw,again,sizeof(raw)) ||
       memcmp(raw+8,&handle,4) || raw[0xf0]>18)return "upgrade_old_item_changed";
    if(!raw[0xf0])return NULL;
    for(uint32_t i=0;i<6;i++)if((state->mask&(1U<<i)) && state->flags[i])selected=1;
    if(!safe_copy(&node,(unsigned char*)a->container+8,sizeof(node)))return "upgrade_old_effect_list_unavailable";
    while(node && walked++<4096) {
        void *next=NULL;
        int32_t id;
        if(!safe_copy(&id,(unsigned char*)node+8,sizeof(id)) ||
           !safe_copy(&next,(unsigned char*)node+0x38,sizeof(next)) || next==node)
            return "upgrade_old_effect_list_unavailable";
        for(uint32_t i=0;i<raw[0xf0];i++) {
            int32_t passive,source;
            void *row=NULL;
            int own_slot=0;
            const char *conflict;
            memcpy(&passive,raw+0x60+i*4,sizeof(passive));
            if(passive!=id || (!selected && !raw[0xf2+i]))continue;
            if(!have_sources) {
                uintptr_t vtable,query;
                if(!safe_copy(&vtable,a->actor,sizeof(vtable)) || !vtable ||
                   !safe_copy(&query,(void*)(vtable+0x238),sizeof(query)) || !query)
                    return "upgrade_old_effect_route_unavailable";
                source_filtered=query==(uintptr_t)(base+0x3d3a10);
                for(uint32_t j=0;j<6;j++)
                    if((state->mask&(1U<<j)) && nr_effect_weapon_slot_source(a,j,&sources[j])!=NR_APPLIED)
                        return "upgrade_old_slot_source_unavailable";
                have_sources=1;
            }
            if(!safe_copy(&row,node,sizeof(row)) || !safe_copy(&source,(unsigned char*)node+0x78,sizeof(source)))
                return "upgrade_old_effect_list_unavailable";
            for(uint32_t j=0;j<6;j++)if((state->mask&(1U<<j)) && sources[j]==source)own_slot=1;
            conflict=attachment_node_conflict(source_filtered,id,source,own_slot,row);
            if(conflict)return conflict;
            break;
        }
        node=next;
    }
    return node?"upgrade_old_effect_list_unavailable":NULL;
}
NR_API int nr_attachment_slots_suspend(const nr_actor_binding *a,void *item,uint32_t handle,nr_attachment_slot_refresh *out) {
    typedef void (*remove_fn)(void*,uint32_t,unsigned char);void *array=NULL,*bits=NULL;uint32_t later[6],i;unsigned char flags[6];
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));
    if(!attachment_controller(a,out->handles,out->flags,&array,&bits)){
        nr_production_log_wait("upgrade_equipment_unavailable",(int)handle);return NR_UNSUPPORTED;
    }
    for(i=0;i<6;i++)if(out->handles[i]==handle)out->mask|=1U<<i;
    if(out->mask) {
        const char *conflict=attachment_remove_conflict(a,item,handle,out);
        if(conflict){nr_production_log_wait(conflict,(int)handle);return NR_UNSUPPORTED;}
    }
    for(i=0;i<6;i++)if(out->mask&(1U<<i)) {
        __try {((remove_fn)(base+0x512e90))(a->controller,i,0);}
        __except(EXCEPTION_EXECUTE_HANDLER){poisoned=1;return NR_UNCERTAIN;}
    }
    if(!attachment_controller(a,later,flags,&array,&bits)){poisoned=1;return NR_UNCERTAIN;}
    for(i=0;i<6;i++)if(later[i]!=((out->mask&(1U<<i))?0:out->handles[i]) || flags[i]!=((out->mask&(1U<<i))?0:out->flags[i])){poisoned=1;return NR_UNCERTAIN;}
    return NR_APPLIED;
}
NR_API int nr_attachment_slots_resume(const nr_actor_binding *a,const nr_attachment_slot_refresh *state) {
    typedef void (*apply_fn)(void*,uint32_t,uint32_t,unsigned char);void *array=NULL,*bits=NULL;uint32_t handles[6],i;unsigned char flags[6];
    if(!state || state->mask&~63U || !attachment_controller(a,handles,flags,&array,&bits))return NR_UNSUPPORTED;
    for(i=0;i<6;i++)if(handles[i]!=((state->mask&(1U<<i))?0:state->handles[i]) || flags[i]!=((state->mask&(1U<<i))?0:state->flags[i]))return NR_STALE;
    for(i=0;i<6;i++)if(state->mask&(1U<<i)) {
        __try {((apply_fn)(base+0x512660))(a->controller,i,state->handles[i],0);}
        __except(EXCEPTION_EXECUTE_HANDLER){poisoned=1;return NR_UNCERTAIN;}
    }
    /* A returned native apply with a changed selected flag is observable and
     * can be rolled back by the same verified source path. Do not poison the
     * actor before the caller has attempted that bounded restoration. */
    if(!attachment_controller(a,handles,flags,&array,&bits))return NR_UNCERTAIN;
    if(memcmp(handles,state->handles,24) || memcmp(flags,state->flags,6))return NR_STALE;
    return NR_APPLIED;
}

NR_API int nr_item_object_read(nr_item_object_status *out) {
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;out->active=(uint32_t)InterlockedCompareExchange(&object_active,0,0);
    out->constructed=(uint64_t)InterlockedCompareExchange64(&object_constructed,0,0);out->destroyed=(uint64_t)InterlockedCompareExchange64(&object_destroyed,0,0);
    out->failed=(uint64_t)InterlockedCompareExchange64(&object_failed,0,0);return NR_APPLIED;
}
NR_API int nr_route_forget(const nr_actor_binding *a,int destroyed) {
    int index=actor_index(a);uint32_t i;
    if(index<0) return NR_UNSUPPORTED;
    for(i=0;i<NR_ISOLATED_SLOTS_PER_ACTOR;i++) if(owned[index][i].occupied) {
        if(destroyed) owned[index][i].occupied=0;
        else if(nr_isolated_remove(a,i)!=NR_APPLIED) return NR_UNCERTAIN;
    }
    memset(&admitted[index],0,sizeof(admitted[index]));return NR_APPLIED;
}
