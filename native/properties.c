#define NR_BUILD
#include "properties.h"
#include "rune_balance.h"
#include <windows.h>
#include <string.h>
#include <math.h>
typedef struct property_owner {nr_actor_binding actor;void *module;nr_property_path paths[NR_PROPERTY_COUNT];nr_property_snapshot cached;} property_owner;
static property_owner owners[NR_MAX_ACTORS];
static SRWLOCK cache_lock=SRWLOCK_INIT;
static uint32_t width(uint32_t f){return f>=1 && f<=3?4:f==4 || f==5?2:f==6 || f==7?1:0;}
static int owner_index(const nr_actor_binding *a){int i;for(i=0;i<NR_MAX_ACTORS;i++)if(owners[i].actor.key==a->key && owners[i].actor.epoch==a->epoch)return i;return -1;}
static void *resolve(const nr_actor_binding *a,const nr_property_path *path) {
    uintptr_t target=(uintptr_t)a->actor;uint32_t i;
    if(!path->depth || path->depth>6 || !path->accessor_rva || !width(path->format))return NULL;
    __try {
        for(i=0;i+1<path->depth;i++){memcpy(&target,(void*)(target+path->offsets[i]),8);if(target<0x10000 || target>=0x800000000000ULL)return NULL;}
    } __except(EXCEPTION_EXECUTE_HANDLER){return NULL;}
    return (void*)(target+path->offsets[path->depth-1]);
}
static int read_value(void *address,const nr_property_path *path,uint32_t *bits) {
    *bits=0;if(!address)return 0;
    __try {memcpy(bits,address,width(path->format));}
    __except(EXCEPTION_EXECUTE_HANDLER){return 0;}
    if(path->mask)*bits=(*bits&path->mask)?1:0;
    if(path->format==NR_F32){float v;memcpy(&v,bits,4);if(!isfinite(v))return 0;}
    return 1;
}
NR_API int nr_properties_bind(void *module,const nr_actor_binding *a,const nr_property_path *paths,uint32_t proofs) {
    int index=-1,i;uint32_t field;
    if(!module || !a || !paths || proofs!=NR_REQUIRED_PROOFS || !nr_route_actor_valid(a))return NR_UNSUPPORTED;
    for(i=0;i<NR_MAX_ACTORS;i++)if(!owners[i].actor.key || owners[i].actor.key==a->key){index=i;break;}
    if(index<0)return NR_FULL;
    for(field=0;field<NR_PROPERTY_COUNT;field++)if(paths[field].accessor_rva) {
        if(!paths[field].depth || paths[field].depth>6 || !width(paths[field].format))return NR_UNSUPPORTED;
        __try {if(memcmp((unsigned char*)module+paths[field].accessor_rva,paths[field].accessor_prefix,16))return NR_UNSUPPORTED;}
        __except(EXCEPTION_EXECUTE_HANDLER){return NR_UNSUPPORTED;}
    }
    owners[index].actor=*a;owners[index].module=module;memcpy(owners[index].paths,paths,sizeof(owners[index].paths));
    return NR_PENDING;
}
NR_API int nr_properties_capture(const nr_actor_binding *a,nr_property_snapshot *out) {
    int index=owner_index(a);uint32_t i;nr_property_snapshot result={0};
    if(!out || index<0)return NR_UNSUPPORTED;
    if(!nr_route_actor_valid(a)){AcquireSRWLockExclusive(&cache_lock);memset(&owners[index].cached,0,sizeof(owners[index].cached));ReleaseSRWLockExclusive(&cache_lock);return NR_STALE;}
    result.actor=a->key;result.epoch=a->epoch;result.uptime_ms=GetTickCount64();
    for(i=0;i<NR_PROPERTY_COUNT;i++) {
        const nr_property_path *path=&owners[index].paths[i];result.values[i].format=path->format;
        result.values[i].status=read_value(resolve(a,path),path,&result.values[i].bits)?1:0;
    }
    if(!owners[index].paths[6].accessor_rva) {
        result.values[6].format=NR_S32;
        result.values[6].status=nr_rune_balance_capture(owners[index].module,a,&result.values[6].bits)==NR_APPLIED?1U:0U;
    }
    if(!nr_route_actor_valid(a))return NR_STALE;
    AcquireSRWLockExclusive(&cache_lock);owners[index].cached=result;ReleaseSRWLockExclusive(&cache_lock);*out=result;return NR_APPLIED;
}
NR_API int nr_properties_cached(uint64_t actor,nr_property_snapshot *out) {
    int i,found=0;if(!out)return NR_UNSUPPORTED;AcquireSRWLockShared(&cache_lock);
    for(i=0;i<NR_MAX_ACTORS;i++)if(owners[i].actor.key==actor){*out=owners[i].cached;found=1;break;}
    ReleaseSRWLockShared(&cache_lock);return found?NR_APPLIED:NR_UNSUPPORTED;
}
NR_API int nr_properties_action(const nr_actor_binding *a,const nr_property_action *action,int ailment) {
    int index=owner_index(a);const nr_property_path *path;void *address;uint32_t before,after;
    if(index<0 || !action || action->abi!=1 || action->field>=NR_PROPERTY_COUNT || !nr_route_actor_valid(a))return NR_UNSUPPORTED;
    path=&owners[index].paths[action->field];address=resolve(a,path);
    if(!address || width(path->format)!=4 || (uintptr_t)address%4 || path->mask || !read_value(address,path,&before) || before!=action->before_bits)return NR_STALE;
    if(ailment) {
        uint32_t group,threshold,active;float target;
        if(action->field<17 || (action->field-17)%3 || path->format!=NR_F32)return NR_UNSUPPORTED;
        group=action->field-1;
        if(!read_value(resolve(a,&owners[index].paths[group]),&owners[index].paths[group],&threshold) ||
           !read_value(resolve(a,&owners[index].paths[group+2]),&owners[index].paths[group+2],&active) || threshold!=action->threshold_bits || active!=action->expected_active)return NR_STALE;
        memcpy(&target,&action->after_bits,4);if(!isfinite(target) || target<0)return NR_UNSUPPORTED;
    } else {
        int32_t target;uint32_t maximum;
        if(action->field!=0 && action->field!=2 && action->field!=4 && action->field!=6)return NR_UNSUPPORTED;
        if(path->format!=NR_S32 && path->format!=NR_U32)return NR_UNSUPPORTED;
        memcpy(&target,&action->after_bits,4);if(target<0)return NR_UNSUPPORTED;
        if(action->field!=6 && (!read_value(resolve(a,&owners[index].paths[action->field+1]),&owners[index].paths[action->field+1],&maximum) || action->after_bits>maximum))return NR_STALE;
    }
    __try {if((uint32_t)InterlockedCompareExchange((LONG volatile*)address,(LONG)action->after_bits,(LONG)action->before_bits)!=action->before_bits)return NR_STALE;}
    __except(EXCEPTION_EXECUTE_HANDLER){return NR_UNCERTAIN;}
    if(!nr_route_actor_valid(a) || resolve(a,path)!=address || !read_value(address,path,&after) || after!=action->after_bits)return NR_UNCERTAIN;
    return NR_APPLIED;
}
NR_API void nr_properties_refresh(void){int i;nr_property_snapshot snapshot;for(i=0;i<NR_MAX_ACTORS;i++)if(owners[i].actor.key)(void)nr_properties_capture(&owners[i].actor,&snapshot);}
NR_API void nr_properties_forget(uint64_t actor,uint64_t epoch){int i;for(i=0;i<NR_MAX_ACTORS;i++)if(owners[i].actor.key==actor && owners[i].actor.epoch==epoch){AcquireSRWLockExclusive(&cache_lock);memset(&owners[i],0,sizeof(owners[i]));ReleaseSRWLockExclusive(&cache_lock);}}
