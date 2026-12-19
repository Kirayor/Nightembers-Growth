#ifndef NR_PROPERTIES_H
#define NR_PROPERTIES_H
#include "native_calls.h"
#define NR_PROPERTY_COUNT 37
/* 0..6 hp/max-hp/fp/max-fp/stamina/max-stamina/runes;
 * 7..14 VGR/MND/END/STR/DEX/INT/FAI/ARC; 15 selected item handle;
 * 16..36 poison/rot/bleed/curse/frost/sleep/madness: threshold,buildup,active. */
typedef struct nr_property_path {
    uint32_t depth,offsets[6],format,mask;
    uint32_t accessor_rva;
    unsigned char accessor_prefix[16];
} nr_property_path;
typedef struct nr_property_value {uint32_t status,bits,format;} nr_property_value;
typedef struct nr_property_snapshot {uint64_t actor,epoch,uptime_ms;nr_property_value values[NR_PROPERTY_COUNT];} nr_property_snapshot;
typedef struct nr_property_action {uint32_t abi,field,before_bits,after_bits,threshold_bits,expected_active;} nr_property_action;
/* Only the verified in-process phase provider binds a layout. No pipe command
 * can declare field semantics or upgrade candidate fields to actual values. */
NR_API int nr_properties_bind(void *module,const nr_actor_binding*,const nr_property_path paths[NR_PROPERTY_COUNT],uint32_t proofs);
NR_API int nr_properties_capture(const nr_actor_binding*,nr_property_snapshot*);
NR_API int nr_properties_cached(uint64_t actor,nr_property_snapshot*);
NR_API int nr_properties_action(const nr_actor_binding*,const nr_property_action*,int ailment);
NR_API void nr_properties_refresh(void);
NR_API void nr_properties_forget(uint64_t actor,uint64_t epoch);
#endif
