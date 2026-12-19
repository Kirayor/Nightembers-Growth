#define NR_BUILD
#include "inventory_provider.h"
#include "native_hook.h"
#include "scheduler.h"
#include <windows.h>
#include <string.h>

static SRWLOCK provider_lock=SRWLOCK_INIT;
static nr_inventory_provider_status state;
/* Independent consumer of the native paired hook, with no semantic publish,
 * actor/item binding or inventory writes. */
static uint32_t word(const unsigned char *p) {uint32_t v;memcpy(&v,p,4);return v;}
static uint64_t pointer(const unsigned char *p) {uint64_t v;memcpy(&v,p,8);return v;}
static int copy(void *out,uintptr_t address,size_t size) {
    if(address<0x10000 || address>=0x800000000000ULL || size>0x800000000000ULL-address)return 0;
    __try {memcpy(out,(const void*)address,size);return 1;}
    __except(EXCEPTION_EXECUTE_HANDLER) {return 0;}
}
static uint32_t classify(const nr_call_result *v,nr_inventory_evidence *out) {
    out->sequence=v->sequence;out->call_id=v->call_id;out->return_ms=v->return_ms;
    out->thread=v->entry.thread;out->input_handle=v->input_after;out->index=(uint32_t)v->return_value;
    if(v->state!=NR_CALL_RETURNED || !v->call_id || v->entry.kind!=2)return NR_INVENTORY_RETURN_MISSING;
    if(v->parent_id || v->depth)return NR_INVENTORY_OVERLAPPING_CALL;
    if((v->readable&0xee)!=0xee || !v->returned_entry_readable)return NR_INVENTORY_READ_MISSING;
    if((int32_t)v->return_value<0 || v->return_value>UINT32_MAX || v->status_after!=0 || out->index>=4096)return NR_INVENTORY_RETURN_REJECTED;
    if(v->input_before!=v->input_after)return NR_INVENTORY_INPUT_CHANGED;
    out->entry_handle=word(v->returned_entry);out->definition=word(v->returned_entry+4);out->quantity=word(v->returned_entry+8);
    if(!out->entry_handle || out->entry_handle!=v->input_after || !out->quantity)return NR_INVENTORY_ENTRY_MISMATCH;
    return NR_INVENTORY_PHASE_UNADMITTED;
}
static uint32_t current(const nr_call_result *v,const nr_inventory_evidence *out) {
    unsigned char header[80],again[80],entry[20],entry_again[20];uint32_t primary,alternate,index=out->index,status;
    uintptr_t owner=(uintptr_t)v->entry.args[0],array,address;
    if(owner<0x10000 || owner>=0x800000000000ULL-0x308 || !copy(header,owner+0x1c8,80) || !copy(&status,owner+0x304,4) || status)return NR_INVENTORY_CURRENT_CHANGED;
    /* These are capacities, not active counts: 1F62A0/754B70 in this image. */
    primary=word(header+0x1c);alternate=word(header+0x0c);
    if(primary>4096 || alternate>4096 || primary+alternate>4096 || index>=primary+alternate)return NR_INVENTORY_CURRENT_CHANGED;
    if(index<primary)array=(uintptr_t)pointer(header+0x40);
    else {index-=primary;array=(uintptr_t)pointer(header+0x30);}
    if(array<0x10000 || array>=0x800000000000ULL-(size_t)index*20)return NR_INVENTORY_CURRENT_CHANGED;
    address=array+(size_t)index*20;
    if(address!=v->returned_entry_address || !copy(entry,address,20) || !copy(again,owner+0x1c8,80) ||
       !copy(entry_again,address,20) || memcmp(header,again,80) || memcmp(entry,entry_again,20) ||
       memcmp(entry,v->returned_entry,20))return NR_INVENTORY_CURRENT_CHANGED;
    return NR_INVENTORY_CURRENT_MATCH;
}
NR_API void nr_inventory_provider_phase(uint64_t run_ms,uint32_t thread,uint32_t group) {
    nr_call_result values[8];uint32_t count,i,admitted=(uint32_t)(nr_admitted_thread() && nr_scheduler_on_admitted_phase());uint64_t stamp=GetTickCount64();
    (void)run_ms;(void)group;
    if(thread!=GetCurrentThreadId())return;
    AcquireSRWLockExclusive(&provider_lock);state.abi=1;state.phase_calls++;
    count=nr_hook_results(values,8,state.last_sequence);
    for(i=0;i<count;i++) {
        nr_inventory_evidence observed={0};uint32_t reason;
        if(values[i].sequence>state.last_sequence+1)state.missing_results+=values[i].sequence-state.last_sequence-1;
        state.last_sequence=values[i].sequence;reason=classify(&values[i],&observed);
        if(reason==NR_INVENTORY_PHASE_UNADMITTED && admitted) {reason=current(&values[i],&observed);observed.checked_ms=stamp;}
        observed.reason=reason;
        memmove(state.records+1,state.records,3*sizeof(state.records[0]));state.records[0]=observed;
        if(state.count<4)state.count++;
    }
    /* CURRENT_MATCH only means that exact entry still exists. An inventory
     * add cannot prove new creation or a player/account owner. */
    ReleaseSRWLockExclusive(&provider_lock);
}
NR_API int nr_inventory_provider_read(nr_inventory_provider_status *out) {
    if(!out)return NR_UNSUPPORTED;
    AcquireSRWLockShared(&provider_lock);*out=state;out->abi=1;ReleaseSRWLockShared(&provider_lock);return NR_APPLIED;
}
