#define NR_BUILD
#include "general_effects.h"
#include "properties.h"
#include "provider_sources.h"
#include "general_field_schema.inc"
#include "resource_field_witnesses.inc"
#include <windows.h>
#include <string.h>
#include <math.h>
#include <stdio.h>
void nr_production_log_wait(const char *step,int result);

static nr_general_profile policy;static void *image;static int enabled,bound;
static uint32_t width(uint32_t format){return format<=3?4:format<=5?2:1;}
static const nr_general_template *entry(int32_t id){uint32_t i;for(i=0;i<policy.template_count;i++)if(policy.templates[i].id==id)return &policy.templates[i];return NULL;}
static int field_index(uint32_t offset,uint32_t format){uint32_t i;for(i=0;i<policy.field_count;i++)if(policy.fields[i].offset==offset && policy.fields[i].format==format)return (int)i;return -1;}
NR_API int nr_general_begin(void *module,const nr_general_profile *p) {
    uint32_t i,j;const uint32_t chains[]={260,292,296,300,780};
    if(enabled || !p || p->magic!=NR_GENERAL_MAGIC || p->abi!=1 || p->image_size!=0x7c5d600 || p->pe_timestamp!=0x69e0dc2a ||
       p->reserved[0] || p->reserved[1] || p->field_count!=sizeof(general_field_schema)/sizeof(general_field_schema[0]) ||
       p->field_count>NR_GENERAL_FIELDS || !p->template_count || p->template_count>NR_GENERAL_TEMPLATES)return NR_UNSUPPORTED;
    for(i=0;i<p->field_count;i++)if(p->fields[i].offset!=general_field_schema[i].offset || p->fields[i].format!=general_field_schema[i].format)return NR_UNSUPPORTED;
    for(i=0;i<p->template_count;i++) {
        const nr_general_template *t=&p->templates[i];float duration;
        if(!((t->id>=9600028 && t->id<=9600186) || (t->id>=9610200 && t->id<=9610208)) || t->reserved || !(t->mask_lo|t->mask_hi) ||
           (p->field_count<32 && t->mask_lo>>p->field_count) || t->mask_hi>>(p->field_count>32?p->field_count-32:0))return NR_UNSUPPORTED;
        for(j=0;j<i;j++)if(p->templates[j].id==t->id)return NR_UNSUPPORTED;
        for(j=0;j<5;j++){int32_t value;memcpy(&value,t->row+chains[j],4);if(value!=-1)return NR_UNSUPPORTED;}
        memcpy(&duration,t->row+8,4);if(duration!=-1)return NR_UNSUPPORTED;
    }
    policy=*p;image=module;enabled=1;return NR_PENDING;
}
int nr_general_enabled(void){return enabled;}
static int support(const nr_actor_binding *actor,const nr_effect_payload *p) {
    const nr_general_template *t;unsigned char actual[1024];uint64_t address;uint64_t seen=0;uint32_t i;
    if(!enabled || !p || p->source!=16 || !p->count || p->count>NR_FIELD_LIMIT || !(t=entry(p->template_id)) ||
       nr_provider_effect_row(t->id,&address,actual)!=NR_APPLIED || memcmp(actual,t->row,1024))return NR_UNSUPPORTED;
    for(i=0;i<p->count;i++) {
        const nr_scalar_field *f=&p->fields[i];int index=field_index(f->offset,f->format);uint64_t mask;
        if(index<0)return NR_UNSUPPORTED;mask=1ULL<<index;
        if(seen&mask || !(((uint64_t)t->mask_hi<<32|t->mask_lo)&mask))return NR_UNSUPPORTED;seen|=mask;
        if(f->format==NR_F32){float value;memcpy(&value,&f->bits,4);if(!isfinite(value) || value<=0)return NR_UNSUPPORTED;}
        else if(width(f->format)<4 && f->bits>>(width(f->format)*8))return NR_UNSUPPORTED;
        if(f->offset==966 && f->bits>=100)return NR_UNSUPPORTED;
    }
    return nr_route_actor_valid(actor)?NR_APPLIED:NR_STALE;
}
int nr_general_resource_fields(const nr_effect_payload *p) {
    if(!p)return 1;
    for(uint32_t i=0;i<p->count;i++){
        const nr_scalar_field *f=&p->fields[i];
        if(f->offset==16 || f->offset==20 || f->offset==24)return 1;
        /* Vigor, Mind and Endurance also affect resource maxima. */
        if(f->format==NR_S8 && f->offset>=798 && f->offset<=800)return 1;
    }
    return 0;
}
int nr_general_getter_fields(const nr_effect_payload *p){uint32_t i;if(!p)return 0;for(i=0;i<p->count;i++)if(p->fields[i].offset==56 || p->fields[i].offset==60 || p->fields[i].offset==64 || p->fields[i].offset==68 || p->fields[i].offset==476)return 1;return 0;}
int nr_general_row_verified(const nr_actor_binding *actor,uint32_t slot,const nr_effect_payload *p) {
    unsigned char actual[1024],expected[1024];const nr_general_template *t;uint32_t i;
    if(!enabled || !p || !(t=entry(p->template_id)) || nr_isolated_snapshot(actor,slot,actual)!=NR_APPLIED)return 0;
    memcpy(expected,t->row,1024);for(i=0;i<p->count;i++)memcpy(expected+p->fields[i].offset,&p->fields[i].bits,width(p->fields[i].format));
    return !memcmp(actual,expected,1024);
}
static int refresh(const nr_actor_binding *actor,uint32_t slot,const nr_effect_payload *p) {
    nr_resource_refresh_result resources;int result;(void)slot;
    /* Non-resource rows are verified by owned bytes and their own getters.
     * A previous resource-bearing row is refreshed separately on transition. */
    if(!nr_general_resource_fields(p))return NR_APPLIED;
    result=nr_resources_refresh_clamped(actor,&resources);
    if(result!=NR_APPLIED)return result;
    if(resources.maximum[0]!=resources.expected[0] || resources.maximum[1]!=resources.expected[1] || resources.maximum[2]!=resources.expected[2])return NR_STALE;
    return NR_APPLIED;
}
static int verify(const nr_actor_binding *actor,uint32_t slot,const nr_effect_payload *p) {
    nr_resource_refresh_result resources;uint32_t values[5],i,j;const uint32_t offsets[]={56,60,64,68,476};
    if(nr_general_resource_fields(p)){
        if(nr_resources_preflight(actor,&resources)!=NR_APPLIED)return NR_STALE;
        for(i=0;i<3;i++)if(resources.maximum[i]!=resources.expected[i])return NR_STALE;
    }
    if(!p)return NR_APPLIED;if(!nr_general_row_verified(actor,slot,p))return NR_STALE;
    if(nr_general_getter_fields(p)) {
        /* A missing optional read path is not an observed mismatch. Only
         * accept a pure attack row after exact live-node and payload checks. */
        int status=nr_isolated_attack_consumption(actor,slot,values);
        if(status==NR_UNSUPPORTED && nr_effect_consumers_ready(actor)!=NR_APPLIED) {
            for(i=0;i<p->count;i++){
                for(j=0;j<5 && offsets[j]!=p->fields[i].offset;j++){}
                if(j==5 || p->fields[i].format!=NR_F32)return NR_STALE;
            }
            if(!nr_general_row_verified(actor,slot,p))return NR_STALE;
            nr_production_log_wait("attack_row_only_no_getter",p->template_id);
            return NR_APPLIED;
        }
        if(status!=NR_APPLIED){nr_production_log_wait("effect_attack_read",status);return NR_STALE;}
        for(i=0;i<p->count;i++)for(j=0;j<5;j++)if(p->fields[i].offset==offsets[j] && p->fields[i].bits!=values[j]){nr_production_log_wait("effect_attack_mismatch_offset",(int)offsets[j]);return NR_STALE;}
        /* Once per changed projection, never on the per-frame inventory scan. */
        {
            char text[128];
            if(sprintf_s(text,sizeof(text),"attack_verified slot=%u bits=%08x,%08x,%08x,%08x,%08x",
                slot,values[0],values[1],values[2],values[3],values[4])>0)
                nr_production_log_wait(text,p->template_id);
        }
    }
    return NR_APPLIED;
}
int nr_general_bind(const nr_actor_binding *actor,uint32_t proofs) {
    nr_property_path paths[NR_PROPERTY_COUNT];uint32_t i;int result;const uint32_t offsets[]={0x140,0x144,0x150,0x154,0x15c,0x160};
    /* Registration only. Resource operations still preflight and read back individually. */
    if(!enabled || proofs!=63 || !nr_route_actor_valid(actor))return NR_UNSUPPORTED;
    memset(paths,0,sizeof(paths));for(i=0;i<6;i++){
        if(offsets[i]!=resource_field_witnesses[i].offset)return NR_UNSUPPORTED;
        paths[i].depth=3;paths[i].offsets[0]=0x1b8;paths[i].offsets[1]=0;paths[i].offsets[2]=offsets[i];paths[i].format=NR_S32;
        paths[i].accessor_rva=resource_field_witnesses[i].rva;memcpy(paths[i].accessor_prefix,resource_field_witnesses[i].prefix,16);
    }
    result=nr_properties_bind(image,actor,paths,proofs);
    if(result!=NR_PENDING){nr_production_log_wait("general_property_bind",result);return result;}
    result=nr_live_host_general_provider(support,refresh,verify,proofs);
    if(result!=NR_PENDING){nr_production_log_wait("general_provider_bind",result);return result;}
    bound=1;return NR_PENDING;
}
NR_API int nr_general_read(nr_general_status *out){if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;out->enabled=(uint32_t)enabled;out->bound=(uint32_t)bound;out->field_count=policy.field_count;out->template_count=policy.template_count;return NR_APPLIED;}
