#ifndef NR_INVENTORY_PROVIDER_H
#define NR_INVENTORY_PROVIDER_H
#include "runtime_gate.h"

/* Inventory observations are separate from creation/ownership receipts.
 * None of these fields admits an item to GameplayCore. */
enum nr_inventory_reason {
    NR_INVENTORY_WAITING=0, NR_INVENTORY_RETURN_MISSING=1,
    NR_INVENTORY_READ_MISSING=2, NR_INVENTORY_RETURN_REJECTED=3,
    NR_INVENTORY_INPUT_CHANGED=4, NR_INVENTORY_ENTRY_MISMATCH=5,
    NR_INVENTORY_PHASE_UNADMITTED=6, NR_INVENTORY_CURRENT_CHANGED=7,
    NR_INVENTORY_CURRENT_MATCH=8, NR_INVENTORY_OVERLAPPING_CALL=9
};
typedef struct nr_inventory_evidence {
    uint64_t sequence,call_id,return_ms,checked_ms;
    uint32_t thread,reason,input_handle,index,entry_handle,definition,quantity,reserved;
} nr_inventory_evidence;
typedef struct nr_inventory_provider_status {
    uint32_t abi,count,creation_confirmed,ownership_confirmed;
    uint64_t last_sequence,missing_results,phase_calls;
    nr_inventory_evidence records[4];
} nr_inventory_provider_status;
/* The registered native task calls this. Only the admitted phase may re-read
 * game memory. No pipe command invokes it or supplies pointers. */
NR_API void nr_inventory_provider_phase(uint64_t run_ms,uint32_t thread,uint32_t group);
NR_API int nr_inventory_provider_read(nr_inventory_provider_status*);
#endif
