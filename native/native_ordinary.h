#ifndef NR_NATIVE_ORDINARY_H
#define NR_NATIVE_ORDINARY_H
#include "native_calls.h"
#define NR_NATIVE_ORDINARY_MAGIC 0x4e524e4f
#define NR_NATIVE_ORDINARY_ATTACHMENTS 128
#define NR_NATIVE_ORDINARY_EFFECTS 512
typedef struct nr_native_ordinary_attachment {int32_t id;unsigned char row[256];} nr_native_ordinary_attachment;
typedef struct nr_native_ordinary_effect {int32_t id;unsigned char row[1024];} nr_native_ordinary_effect;
typedef struct nr_native_ordinary_profile {
    uint32_t magic,abi,image_size,pe_timestamp,attachment_count,effect_count,attachment_bytes,reserved;
    nr_native_ordinary_attachment attachments[NR_NATIVE_ORDINARY_ATTACHMENTS];
    nr_native_ordinary_effect effects[NR_NATIVE_ORDINARY_EFFECTS];
} nr_native_ordinary_profile;
typedef struct nr_native_ordinary_status {uint32_t abi,enabled,bound,attachment_count,effect_count,reserved;} nr_native_ordinary_status;
NR_API int nr_native_ordinary_begin(void*,const nr_native_ordinary_profile*);
NR_API int nr_native_ordinary_read(nr_native_ordinary_status*);
int nr_native_ordinary_enabled(void);
int nr_native_ordinary_bind(void);
int nr_native_ordinary_contains(int32_t attachment);
int nr_native_ordinary_preserve_effect(int32_t id);
int nr_native_ordinary_check(int32_t attachment,int32_t *failed_row);
int nr_native_ordinary_loaded(int32_t attachment);
int nr_native_ordinary_loaded_row(int32_t attachment,unsigned char out[68]);
int nr_native_ordinary_cache(const nr_actor_binding*,void*,uint32_t,uint32_t,const int32_t[3],nr_attachment_cache_result*);
#endif
