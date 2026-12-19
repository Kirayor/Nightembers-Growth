#define NR_BUILD
#include "native_ordinary.h"
#include "provider_sources.h"
#include <string.h>
#include "trial_cost_dependencies.inc"

static nr_native_ordinary_profile policy;static int enabled,bound;
NR_API int nr_native_ordinary_begin(void *image,const nr_native_ordinary_profile *input) {
    uint32_t i,j;(void)image;
    if(enabled || !input || input->magic!=NR_NATIVE_ORDINARY_MAGIC || input->abi!=1 || input->image_size!=0x7c5d600 || input->pe_timestamp!=0x69e0dc2a ||
       input->reserved || !input->attachment_count || input->attachment_count>NR_NATIVE_ORDINARY_ATTACHMENTS ||
       input->effect_count>NR_NATIVE_ORDINARY_EFFECTS || input->attachment_bytes<36 || input->attachment_bytes>256)return NR_UNSUPPORTED;
    for(i=0;i<input->attachment_count;i++) {
        if(input->attachments[i].id<=0)return NR_UNSUPPORTED;
        for(j=0;j<i;j++)if(input->attachments[i].id==input->attachments[j].id)return NR_UNSUPPORTED;
    }
    for(i=0;i<input->effect_count;i++) {
        if(input->effects[i].id<=0)return NR_UNSUPPORTED;
        for(j=0;j<i;j++)if(input->effects[i].id==input->effects[j].id)return NR_UNSUPPORTED;
    }
    policy=*input;enabled=1;return NR_PENDING;
}
int nr_native_ordinary_enabled(void){return enabled;}
int nr_native_ordinary_bind(void){if(!enabled)return NR_UNSUPPORTED;bound=1;return NR_PENDING;}
int nr_native_ordinary_contains(int32_t id){uint32_t i;if(enabled)for(i=0;i<policy.attachment_count;i++)if(policy.attachments[i].id==id)return 1;return 0;}
int nr_native_ordinary_preserve_effect(int32_t id){uint32_t i;if(enabled)for(i=0;i<policy.effect_count;i++)if(policy.effects[i].id==id)return 1;return 0;}
int nr_native_ordinary_check(int32_t attachment, int32_t *failed_row) {
    unsigned char row[1024];uint32_t i;uint64_t address;int found=0;
    *failed_row=attachment;
    if(!enabled)return NR_UNSUPPORTED;
    for(i=0;i<policy.attachment_count;i++)if(policy.attachments[i].id==attachment) {
        found=1;
        if(nr_provider_attachment_row(attachment,policy.attachment_bytes,row)!=NR_APPLIED || memcmp(row,policy.attachments[i].row,policy.attachment_bytes))return NR_STALE;
        break;
    }
    if(!found)return NR_UNSUPPORTED;
    /* Only real SpEffect rows are pinned here. overrideEffectId is retained in
     * the original attachment; it is never passed to actor_apply as a root. */
    for(i=0;i<sizeof(cost_rows)/sizeof(cost_rows[0]);i++) {
        if(cost_rows[i].id!=attachment)continue;
        for(int n=0;n<cost_rows[i].count;n++) {
            int pos=cost_rows[i].start+n, index=cost_dependencies[pos].index;
            int id=cost_dependencies[pos].id;
            *failed_row=id;
            if((uint32_t)index>=policy.effect_count || policy.effects[index].id!=id ||
               nr_provider_effect_row(id,&address,row)!=NR_APPLIED ||
               memcmp(row,policy.effects[index].row,1024))return NR_STALE;
        }
        return NR_APPLIED;
    }
    return NR_UNSUPPORTED;
}
int nr_native_ordinary_loaded(int32_t attachment) {
    int32_t failed_row;
    return nr_native_ordinary_check(attachment,&failed_row);
}
int nr_native_ordinary_loaded_row(int32_t attachment,unsigned char out[68]) {
    uint32_t i;int result;
    if(!out)return NR_UNSUPPORTED;memset(out,0,68);
    if(!enabled || !bound || policy.attachment_bytes!=68)return NR_UNSUPPORTED;
    result=nr_native_ordinary_loaded(attachment);if(result!=NR_APPLIED)return result;
    for(i=0;i<policy.attachment_count;i++)if(policy.attachments[i].id==attachment) {
        if(nr_provider_attachment_row(attachment,68,out)!=NR_APPLIED || memcmp(out,policy.attachments[i].row,68)) {
            memset(out,0,68);return NR_STALE;
        }
        return NR_APPLIED;
    }
    return NR_UNSUPPORTED;
}
int nr_native_ordinary_cache(const nr_actor_binding *actor,void *item,uint32_t handle,uint32_t definition,const int32_t expected[3],nr_attachment_cache_result *out) {
    uint32_t i;
    if(!enabled || !bound || !expected || !out)return NR_UNSUPPORTED;
    for(i=0;i<3;i++)if(nr_native_ordinary_contains(expected[i]) && nr_native_ordinary_loaded(expected[i])!=NR_APPLIED)return NR_STALE;
    if(nr_attachment_native_cache(actor,item,handle,definition,expected,out)!=NR_APPLIED)return NR_STALE;
    for(i=0;i<3;i++)if(nr_native_ordinary_contains(expected[i]) && nr_native_ordinary_loaded(expected[i])!=NR_APPLIED)return NR_STALE;
    return NR_APPLIED;
}
NR_API int nr_native_ordinary_read(nr_native_ordinary_status *out) {
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;out->enabled=(uint32_t)enabled;out->bound=(uint32_t)bound;
    out->attachment_count=policy.attachment_count;out->effect_count=policy.effect_count;return NR_APPLIED;
}
