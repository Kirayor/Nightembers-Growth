#ifndef NR_GENERAL_EFFECTS_H
#define NR_GENERAL_EFFECTS_H
#include "live_host.h"
#define NR_GENERAL_MAGIC 0x4e524745
#define NR_GENERAL_FIELDS 48
#define NR_GENERAL_TEMPLATES 192
typedef struct nr_general_field {uint32_t offset,format;} nr_general_field;
typedef struct nr_general_template {int32_t id;uint32_t mask_lo,mask_hi,reserved;unsigned char row[1024];} nr_general_template;
typedef struct nr_general_profile {
    uint32_t magic,abi,image_size,pe_timestamp,field_count,template_count,reserved[2];
    nr_general_field fields[NR_GENERAL_FIELDS];nr_general_template templates[NR_GENERAL_TEMPLATES];
} nr_general_profile;
NR_API int nr_general_begin(void*,const nr_general_profile*);
int nr_general_bind(const nr_actor_binding*,uint32_t proofs);
int nr_general_enabled(void);
int nr_general_row_verified(const nr_actor_binding*,uint32_t slot,const nr_effect_payload*);
int nr_general_resource_fields(const nr_effect_payload*);
int nr_general_getter_fields(const nr_effect_payload*);
typedef struct nr_general_status {uint32_t abi,enabled,bound,field_count,template_count,reserved;} nr_general_status;
NR_API int nr_general_read(nr_general_status*);
#endif
