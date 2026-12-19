#define NR_BUILD
#include "existing_equipment.h"
#include "scheduler.h"
#include <windows.h>
#include <string.h>
static SRWLOCK existing_lock=SRWLOCK_INIT;
static nr_existing_equipment published;
void nr_existing_equipment_phase(void) {
    nr_existing_equipment out={0};nr_provider_sources source;nr_equipment_source again;nr_marker_item items[6];uint32_t i,target;
    out.abi=1;out.read_ms=GetTickCount64();out.reason=1;
    if(!nr_scheduler_on_observed_phase())goto done;
    nr_provider_sources_read(&source);out.process_started=source.process_started;out.steam_id=source.steam_id;
    if(!source.profile_valid || !source.phase_current || !source.account_status || nr_provider_account_now()!=source.steam_id)goto done;
    out.reason=2;
    if(nr_provider_equipment_at_event(&out.equipment)!=NR_APPLIED || out.equipment.actor!=source.actor)goto done;
    out.reason=3;
    /* This existing helper independently checks vtable, handle-generation slot,
     * exact local primary/alternate inventory membership and a stable reread.
     * It works before the creation tracker has seen any birth or mapped item. */
    if(nr_creation_marker_items(out.equipment.actor,out.equipment.handles,items,&out.creation_epoch)!=NR_APPLIED)goto done;
    for(i=0;i<6;i++) {
        nr_existing_equipment_item *v=out.items+i;v->item=items[i];
        if(v->item.handle==UINT32_MAX)continue;
        (void)nr_provider_quality(v->item.definition,&v->quality);
        (void)nr_provider_weapon_metadata(v->item.definition,v->item.custom_id,&v->metadata);
        if(v->metadata.custom_status) {
            memcpy(&target,v->metadata.custom+4,4);
            if(target!=v->metadata.base_definition)v->metadata.custom_status=0;
        }
    }
    out.reason=4;
    if(nr_provider_equipment_at_event(&again)!=NR_APPLIED || again.actor!=out.equipment.actor ||
       again.actor_epoch!=out.equipment.actor_epoch || memcmp(again.handles,out.equipment.handles,sizeof(again.handles)) ||
       memcmp(again.selected_slots,out.equipment.selected_slots,sizeof(again.selected_slots)) || nr_provider_account_now()!=out.steam_id)goto done;
    out.valid=1;out.reason=0;
done:
    out.read_ms=GetTickCount64();
    AcquireSRWLockExclusive(&existing_lock);published=out;ReleaseSRWLockExclusive(&existing_lock);
}
NR_API int nr_existing_equipment_read(nr_existing_equipment *out) {
    if(!out)return NR_UNSUPPORTED;
    AcquireSRWLockShared(&existing_lock);*out=published;ReleaseSRWLockShared(&existing_lock);out->abi=1;return NR_APPLIED;
}
