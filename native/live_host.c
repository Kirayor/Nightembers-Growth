#define NR_BUILD
#include "binding_rotation.h"
#include "flask_source.h"
#include "rune_proc.h"
#include "live_host.h"
#include "properties.h"
#include "creation_receipts.h"
#include "growth_feedback.h"
#include "general_effects.h"
#include "native_ordinary.h"
#include <windows.h>
#include <stdio.h>
#include <string.h>
#include <math.h>

typedef struct projection { int used;char source[128];nr_effect_payload plan; } projection;
static nr_actor_binding actors[NR_MAX_ACTORS];
static projection projected[NR_MAX_ACTORS][NR_SLOTS_PER_ACTOR];
static uint32_t actor_count;
static nr_item_binding items[NR_MAX_ACTORS][NR_SLOTS_PER_ACTOR];
static nr_attachment_refresh_fn attachment_refresh;
static nr_attachment_verify_fn attachment_verify;
static int identity_attachments;
static int32_t identity_ids[1024],identity_legacy[1024];static uint32_t identity_count,identity_legacy_count;
static nr_effect_support_fn effect_support;
static nr_effect_refresh_fn effect_refresh;
static nr_effect_verify_fn effect_verify;
static int32_t hp_templates[3];static uint32_t hp_template_count;
static int scalar_effects,general_effects;static int32_t scalar_physical[3],scalar_hp[3];
static uint64_t native_dispatch_ticket;static uint32_t native_dispatch_mask;
static unsigned char native_rebind_pending[NR_MAX_ACTORS][NR_SLOTS_PER_ACTOR];
static const uint32_t attack_offsets[5]={56,60,64,68,476};
static int scalar_support(const nr_actor_binding *actor,const nr_effect_payload *p) {
    uint32_t i,j,k,mask=0;float value;unsigned char row[1024];uint64_t address;
    if(!p)return NR_UNSUPPORTED;
    for(i=0;i<3;i++) {
        if(p->template_id==scalar_hp[i] && p->count==1 && p->fields[0].format==NR_F32 && p->fields[0].offset==16) {
            memcpy(&value,&p->fields[0].bits,4);if(!isfinite(value) || value<=0 || value>1)return NR_UNSUPPORTED;break;
        }
        if(p->template_id==scalar_physical[i] && p->count==5) {
            for(j=0;j<5;j++) {
                if(p->fields[j].format!=NR_F32)return NR_UNSUPPORTED;
                memcpy(&value,&p->fields[j].bits,4);if(!isfinite(value) || value<1 || value>4)return NR_UNSUPPORTED;
                for(k=0;k<5;k++)if(p->fields[j].offset==attack_offsets[k])break;
                if(k==5 || mask&(1U<<k))return NR_UNSUPPORTED;mask|=1U<<k;
            }
            if(mask!=31)return NR_UNSUPPORTED;break;
        }
    }
    if(i==3 || nr_hp_template_ready(actor,p->template_id)!=NR_APPLIED || nr_provider_effect_row(p->template_id,&address,row)!=NR_APPLIED)return NR_UNSUPPORTED;
    if(p->count==5){uint32_t bits;memcpy(&bits,row+16,4);if(bits!=0x3f800000)return NR_UNSUPPORTED;}
    for(j=0;j<5;j++){uint32_t bits;memcpy(&bits,row+attack_offsets[j],4);if(bits!=0x3f800000)return NR_UNSUPPORTED;}
    return NR_APPLIED;
}
static int scalar_refresh(const nr_actor_binding *actor,uint32_t slot,const nr_effect_payload *p) {
    nr_hp_refresh_result hp;nr_effect_consumption consumed;(void)slot;
    if(!p || p->fields[0].offset==16)return nr_hp_refresh_clamped(actor,&hp);
    if(nr_isolated_consumption(actor,slot,&consumed)!=NR_APPLIED ||
       nr_hp_refresh_preflight(actor,&hp)!=NR_APPLIED || hp.max_hp!=hp.expected_max_hp)return NR_STALE;
    return NR_APPLIED;
}
static int scalar_verify(const nr_actor_binding *actor,uint32_t slot,const nr_effect_payload *p) {
    nr_hp_refresh_result hp;nr_effect_consumption consumed;uint32_t bits[5],i,j;
    if(nr_hp_refresh_preflight(actor,&hp)!=NR_APPLIED || hp.max_hp!=hp.expected_max_hp)return NR_STALE;
    if(!p)return NR_APPLIED;
    if(nr_isolated_consumption(actor,slot,&consumed)!=NR_APPLIED || !consumed.hp_status || consumed.max_hp!=hp.max_hp)return NR_STALE;
    if(p->count==1)return consumed.hp_node_bits==p->fields[0].bits?NR_APPLIED:NR_STALE;
    if(nr_isolated_attack_consumption(actor,slot,bits)!=NR_APPLIED)return NR_STALE;
    for(i=0;i<p->count;i++) {
        for(j=0;j<5;j++)if(p->fields[i].offset==attack_offsets[j])break;
        if(j==5 || bits[j]!=p->fields[i].bits)return NR_STALE;
    }
    return NR_APPLIED;
}
static int hp_support(const nr_actor_binding *actor,const nr_effect_payload *p) {
    uint32_t i;
    if(!p || p->count!=1 || p->fields[0].offset!=16 || p->fields[0].format!=NR_F32)return NR_UNSUPPORTED;
    for(i=0;i<hp_template_count;i++)if(p->template_id==hp_templates[i])return nr_hp_template_ready(actor,p->template_id);
    return NR_UNSUPPORTED;
}
static int hp_refresh(const nr_actor_binding *actor,uint32_t slot,const nr_effect_payload *p) {
    nr_hp_refresh_result result;(void)slot;(void)p;return nr_hp_refresh_clamped(actor,&result);
}
static int hp_verify(const nr_actor_binding *actor,uint32_t slot,const nr_effect_payload *p) {
    nr_hp_refresh_result hp;nr_effect_consumption consumed;
    if(nr_hp_refresh_preflight(actor,&hp)!=NR_APPLIED || hp.max_hp!=hp.expected_max_hp)return NR_STALE;
    if(!p)return NR_APPLIED;
    return nr_isolated_consumption(actor,slot,&consumed)==NR_APPLIED && consumed.hp_status &&
        consumed.hp_node_bits==p->fields[0].bits && consumed.max_hp==hp.max_hp?NR_APPLIED:NR_STALE;
}
static int consumption_json(const nr_actor_binding *actor,uint32_t slot,const nr_effect_payload *plan,char out[384]) {
    if(general_effects && !nr_general_resource_fields(plan) && !nr_general_getter_fields(plan)){
        strcpy_s(out,384,"null");return 1;
    }
    nr_effect_consumption value;int status=nr_isolated_consumption(actor,slot,&value);
    if(status==NR_UNSUPPORTED){strcpy_s(out,384,"null");return 1;}
    if(status!=NR_APPLIED)return 0;
    return sprintf_s(out,384,"{\"hp_node_bits\":%u,\"physical_node_bits\":%u,\"hp_aggregate_bits\":%u,\"hp_status\":%u,\"hp\":%d,\"max_hp\":%d}",
        value.hp_node_bits,value.physical_node_bits,value.hp_aggregate_bits,value.hp_status,value.hp,value.max_hp)>0;
}
static int verification_json(const nr_actor_binding *actor,uint32_t slot,const nr_effect_payload *p,char out[384]) {
    uint32_t i;int written,count=0;
    if(!general_effects){out[0]=0;return 1;}
    if(!nr_general_row_verified(actor,slot,p))return 0;
    if(nr_general_getter_fields(p) && nr_effect_consumers_ready(actor)!=NR_APPLIED){
        uint32_t values[5],j,offsets[5]={56,60,64,68,476};
        int status=nr_isolated_attack_consumption(actor,slot,values);
        if(status==NR_APPLIED){
            for(i=0;i<p->count;i++)for(j=0;j<5;j++)
                if(p->fields[i].offset==offsets[j] && p->fields[i].bits!=values[j])return 0;
        }else if(status!=NR_UNSUPPORTED)return 0;
        else
        return sprintf_s(out,384,",\"verification_scope\":\"owned-template-row\",\"template_row_verified\":true,\"configured_filters_verified\":true,\"condition_activation_verified\":false,\"node_getter_offsets\":[],\"resource_cache_refresh_verified\":%s",nr_general_resource_fields(p)?"true":"false")>0;
    }
    written=sprintf_s(out,384,",\"verification_scope\":\"owned-template-row\",\"template_row_verified\":true,\"configured_filters_verified\":true,\"condition_activation_verified\":false,\"node_getter_offsets\":[");
    if(written<0)return 0;
    for(i=0;i<p->count;i++)if(p->fields[i].offset==56 || p->fields[i].offset==60 || p->fields[i].offset==64 || p->fields[i].offset==68 || p->fields[i].offset==476) {
        int added=sprintf_s(out+written,384-(size_t)written,"%s%u",count?",":"",p->fields[i].offset);if(added<0)return 0;written+=added;count++;
    }
    return sprintf_s(out+written,384-(size_t)written,"],\"resource_cache_refresh_verified\":%s",nr_general_resource_fields(p)?"true":"false")>0;
}
static int item_snapshot(const nr_actor_binding *actor,const nr_item_binding *item,int32_t out[3]) {
    return item->proxy?nr_attachment_snapshot(actor,item->proxy,item->item,item->handle,item->definition,out):
                       nr_attachment_snapshot_owned(actor,item->item,item->handle,item->definition,out);
}
static int identity_contains(int32_t id,const int32_t *ids,uint32_t count) {
    uint32_t i;for(i=0;i<count;i++)if(ids[i]==id)return 1;return 0;
}
static int identity_verify(const nr_actor_binding *actor,const nr_item_binding *item,const int32_t after[3]) {
    if(nr_native_ordinary_enabled()) {
        nr_attachment_cache_result cache;
        return nr_native_ordinary_cache(actor,item->item,item->handle,item->definition,after,&cache);
    }
    return nr_attachment_identity_cache(actor,item->item,item->handle,item->definition,after);
}
void nr_production_log_wait(const char *step,int result);
extern void nr_respawn_bonus(const nr_actor_binding*,const char*,const nr_effect_payload*);
static int identity_preflight(const nr_actor_binding *actor,const nr_item_binding *item,const nr_attachment_payload *plan) {
    uint32_t i;
    if(identity_verify(actor,item,plan->before)!=NR_APPLIED)return NR_STALE;
    for(i=0;i<3;i++)if(plan->before[i]!=plan->after[i]) {
        int native_before=nr_native_ordinary_contains(plan->before[i]),native_after=nr_native_ordinary_contains(plan->after[i]);
        if((native_before || native_after) && i==0)return NR_UNSUPPORTED;
        if(plan->before[i]!=-1 && !identity_contains(plan->before[i],identity_ids,identity_count) &&
           !identity_contains(plan->before[i],identity_legacy,identity_legacy_count) && !native_before)return NR_UNSUPPORTED;
        if(plan->after[i]!=-1 && !identity_contains(plan->after[i],identity_ids,identity_count) && !native_after)return NR_UNSUPPORTED;
        if(native_after) {
            int32_t failed_row;
            if(nr_native_ordinary_check(plan->after[i],&failed_row)!=NR_APPLIED) {
                nr_production_log_wait("upgrade_cost_row_unavailable",failed_row);
                return NR_UNSUPPORTED;
            }
        }
    }
    return NR_APPLIED;
}
static int attachment_decode(const nr_operation *op,nr_attachment_payload *out) {
    if(op->payload_size!=sizeof(*out) || !op->item_revision)return 0;
    memcpy(out,op->payload,sizeof(*out));return out->abi==1 && !out->reserved && out->item_key;
}
static nr_item_binding *item_lookup(int actor,const nr_operation *op,const nr_attachment_payload *payload) {
    int i;for(i=0;i<NR_SLOTS_PER_ACTOR;i++)if(items[actor][i].key==payload->item_key && items[actor][i].revision==op->item_revision &&
        items[actor][i].handle==payload->handle && items[actor][i].definition==payload->definition)return &items[actor][i];
    return NULL;
}
static int lookup(const nr_operation *op) {
    uint32_t i;for(i=0;i<actor_count;i++)if(actors[i].key==op->actor_key && actors[i].epoch==op->actor_epoch && nr_route_actor_valid(&actors[i]))return (int)i;
    return -1;
}
static int source_slot(int index,const nr_operation *op) {
    int i;for(i=0;i<NR_SLOTS_PER_ACTOR;i++)if(projected[index][i].used && !strcmp(projected[index][i].source,op->source_key))return i;
    return -1;
}
static uint32_t width(uint32_t format) { return format>=1 && format<=3?4:format==4 || format==5?2:format==6 || format==7?1:0; }
static int decode(const nr_operation *op,nr_effect_payload *plan) {
    if(op->payload_size<16 || op->payload_size>sizeof(*plan))return 0;
    memset(plan,0,sizeof(*plan));memcpy(plan,op->payload,op->payload_size);
    return plan->abi==1 && plan->count<=NR_FIELD_LIMIT && op->payload_size==16+plan->count*sizeof(nr_scalar_field);
}
static int observe(void *unused,const nr_operation *op,nr_snapshot *out) {
    int index=lookup(op),slot;unsigned char row[NR_PARAM_SIZE];projection *p;int written;uint32_t i;char consumed[384];
    (void)unused;
    if(index<0)return 0;
    out->actor_key=actors[index].key;out->actor_epoch=actors[index].epoch;out->item_revision=0;
    if(op->kind==NR_ATTACHMENT_REPLACE) {
        nr_attachment_payload plan;nr_item_binding *item;int32_t actual[3];int refreshed;
        if(!attachment_decode(op,&plan) || !(item=item_lookup(index,op,&plan)) ||
           item_snapshot(&actors[index],item,actual)!=NR_APPLIED)return 0;
        refreshed=attachment_verify && attachment_verify(&actors[index],item,plan.after)==NR_APPLIED;
        out->item_revision=item->revision;
        written=sprintf_s((char*)out->data,NR_BLOB,"{\"item_key\":%llu,\"item_revision\":%llu,\"handle\":%u,\"definition\":%u,\"attach_slots\":[%d,%d,%d],\"actor_refresh_verified\":%s,\"attachment_identity_verified\":%s,\"verification_scope\":\"%s\"}",
                         (unsigned long long)item->key,(unsigned long long)item->revision,item->handle,item->definition,actual[0],actual[1],actual[2],
                         refreshed && !identity_attachments?"true":"false",refreshed && identity_attachments?"true":"false",
                         identity_attachments?(nr_native_ordinary_enabled()?"native_attachment_cache_and_dispatch":"listener_free_identity_cache"):"actor_refresh");
        if(written>0 && nr_native_ordinary_enabled()) {
            int ordinary_slot=nr_native_ordinary_contains(actual[2])?2:1;
            written--;written+=sprintf_s((char*)out->data+written,NR_BLOB-(size_t)written,
                ",\"native_attachment_cache_verified\":%s,\"native_ordinary_attachment\":%d,\"native_ordinary_slot\":%d,\"native_dispatch_slot_mask\":%u,\"native_condition_activation_verified\":false}",
                refreshed?"true":"false",nr_native_ordinary_contains(actual[ordinary_slot])?actual[ordinary_slot]:-1,ordinary_slot,native_dispatch_ticket==op->ticket?native_dispatch_mask:0);
        }
        if(written<0)return 0;out->size=(uint32_t)written;return 1;
    }
    if(op->item_revision)return 0;
    if(op->kind==NR_RESOURCE_DELTA || op->kind==NR_AILMENT_ADD) {
        if(scalar_effects)return 0;
        if(op->payload_size==sizeof(nr_rune_proc_action)) {
            if(nr_rune_proc_receipt(&actors[index],op,(char*)out->data,NR_BLOB,&out->size))return 1;
            strcpy_s((char*)out->data,NR_BLOB,"{\"native_rune_proc\":false}");out->size=(uint32_t)strlen((char*)out->data);return 1;
        }
        if(op->payload_size==sizeof(nr_flask_action)) {
            if(nr_flask_action_receipt(&actors[index],op,(char*)out->data,NR_BLOB,&out->size))return 1;
            strcpy_s((char*)out->data,NR_BLOB,"{\"native_flask\":false}");out->size=(uint32_t)strlen((char*)out->data);return 1;
        }
        nr_property_action action;nr_property_snapshot values;
        if(op->payload_size!=sizeof(action))return 0;memcpy(&action,op->payload,sizeof(action));
        if(action.field>=NR_PROPERTY_COUNT || nr_properties_capture(&actors[index],&values)!=NR_APPLIED || !values.values[action.field].status)return 0;
        written=sprintf_s((char*)out->data,NR_BLOB,"{\"property\":%u,\"bits\":%u,\"format\":%u}",action.field,values.values[action.field].bits,values.values[action.field].format);
        if(written<0)return 0;out->size=(uint32_t)written;return 1;
    }
    if(op->kind!=NR_EFFECT_UPSERT && op->kind!=NR_EFFECT_REMOVE)return 0;
    slot=source_slot(index,op);
    if(slot<0) { strcpy_s((char*)out->data,NR_BLOB,"{\"present\":false}");out->size=(uint32_t)strlen((char*)out->data);return 1; }
    p=&projected[index][slot];if(nr_isolated_snapshot(&actors[index],(uint32_t)slot,row)!=NR_APPLIED)return 0;
    written=sprintf_s((char*)out->data,NR_BLOB,"{\"present\":true,\"native_slot\":%d,\"native_id\":%d,\"native_source\":%d,\"fields\":[",slot,p->plan.template_id,p->plan.source);
    for(i=0;i<p->plan.count;i++) {
        uint32_t bits=0,size=width(p->plan.fields[i].format);int added;
        if(!size || p->plan.fields[i].offset>NR_PARAM_SIZE-size)return 0;
        memcpy(&bits,row+p->plan.fields[i].offset,size);
        added=sprintf_s((char*)out->data+written,NR_BLOB-(size_t)written,"%s{\"offset\":%u,\"format\":%u,\"bits\":%u}",i?",":"",p->plan.fields[i].offset,p->plan.fields[i].format,bits);
        if(added<0)return 0;written+=added;
    }
    if(!consumption_json(&actors[index],(uint32_t)slot,&p->plan,consumed))return 0;
    {char verification[384];int added;if(!verification_json(&actors[index],(uint32_t)slot,&p->plan,verification))return 0;
     added=_snprintf_s((char*)out->data+written,NR_BLOB-(uint32_t)written,_TRUNCATE,"],\"engine_consumption\":%s%s}",consumed,verification);
     if(added<0)return 0;out->size=(uint32_t)(written+added);return 1;}
}
/* Once removal is confirmed the slot no longer exists in the actor list.
 * A later refresh failure must not leave a ghost in the next frame's snapshot. */
static int remove_projection(uint32_t index,uint32_t slot) {
    projection *p;
    int needs_refresh;
    if(slot>=NR_SLOTS_PER_ACTOR)return 0;
    p=&projected[index][slot];
    needs_refresh=p->used && (!general_effects || nr_general_resource_fields(&p->plan));
    if(nr_isolated_remove(&actors[index],slot)!=NR_APPLIED)return 0;
    if(p->used)nr_respawn_bonus(&actors[index],p->source,NULL);
    p->used=0;
    if(!needs_refresh)return 1;
    if(!effect_refresh || !effect_verify || effect_refresh(&actors[index],slot,NULL)!=NR_APPLIED ||
       effect_verify(&actors[index],slot,NULL)!=NR_APPLIED){
        nr_production_log_wait("effect_removed_refresh_unverified",p->plan.template_id);
        return 0;
    }
    return 1;
}
static int apply(void *unused,const nr_operation *op,uint32_t slot,const nr_snapshot *before) {
    int index=lookup(op);nr_effect_payload plan;projection *p;int actual;
    (void)unused;(void)before;if(index<0)return 0;
    if(op->kind==NR_ATTACHMENT_REPLACE) {
        nr_attachment_payload attachment;nr_item_binding *item;int result,native_switch;nr_attachment_slot_refresh refresh_state;
        if(!attachment_refresh || !attachment_verify)return -NR_UNSUPPORTED;
        if(!attachment_decode(op,&attachment) || !(item=item_lookup(index,op,&attachment)))return -NR_STALE;
        if(identity_attachments) {
            result=identity_preflight(&actors[index],item,&attachment);
            if(result!=NR_APPLIED)return -result;
        }
        native_switch=0;
        if(nr_native_ordinary_enabled()){
            int32_t old_effects[2]={0},new_effects[2]={0};
            int old_count=0,new_count=0;
            for(int s=1;s<3;s++){
                if(nr_native_ordinary_contains(attachment.before[s]))old_effects[old_count++]=attachment.before[s];
                if(nr_native_ordinary_contains(attachment.after[s]))new_effects[new_count++]=attachment.after[s];
            }
            /* Moving the same passive to the last slot only changes the
             * equipment text. Keep its already-dispatched actor effect. */
            native_switch=old_count!=new_count || memcmp(old_effects,new_effects,sizeof(old_effects)) ||
                (new_count && native_rebind_pending[index][item-items[index]]);
        }
        memset(&refresh_state,0,sizeof(refresh_state));native_dispatch_ticket=op->ticket;native_dispatch_mask=0;
        if(native_switch) {
            result=nr_attachment_slots_suspend(&actors[index],item->item,item->handle,&refresh_state);
            if(result!=NR_APPLIED)return result==NR_STALE || result==NR_UNSUPPORTED?-result:-NR_UNCERTAIN;
        }
        result=item->proxy?nr_attachment_candidate(&actors[index],item->proxy,item->item,item->handle,item->definition,attachment.before,attachment.after):
                           nr_attachment_candidate_owned(&actors[index],item->item,item->handle,item->definition,attachment.before,attachment.after);
        if(native_switch) {
            int resumed=nr_attachment_slots_resume(&actors[index],&refresh_state);
            if(resumed!=NR_APPLIED) {
                /* The candidate is still uncommitted to the creation journal.
                 * Detach its current cache through the same source-checked
                 * native route, reverse that exact candidate, then restore
                 * the original six-slot state. Never declare an unknown
                 * partial native call restored. */
                nr_attachment_slot_refresh rollback_state;int reversed;
                if(result!=NR_PENDING || nr_attachment_slots_suspend(&actors[index],item->item,item->handle,&rollback_state)!=NR_APPLIED)return -NR_UNCERTAIN;
                reversed=item->proxy?nr_attachment_candidate(&actors[index],item->proxy,item->item,item->handle,item->definition,attachment.after,attachment.before):
                                     nr_attachment_candidate_owned(&actors[index],item->item,item->handle,item->definition,attachment.after,attachment.before);
                if(reversed!=NR_PENDING || nr_attachment_slots_resume(&actors[index],&refresh_state)!=NR_APPLIED)return -NR_UNCERTAIN;
                return -NR_STALE;
            }
            native_dispatch_mask=refresh_state.mask;
            if(result!=NR_PENDING)return result==NR_STALE || result==NR_UNSUPPORTED?-result:-NR_UNCERTAIN;
        }
        if(result!=NR_PENDING)return result==NR_STALE || result==NR_UNSUPPORTED?-result:0;
        if(attachment_refresh(&actors[index],item,attachment.after)!=NR_APPLIED)return 0;
        if(identity_attachments && nr_creation_attachment_committed((uint64_t)(uintptr_t)actors[index].actor,item->key,item->revision,
                item->handle,item->definition,attachment.before,attachment.after)!=NR_APPLIED)return 0;
        native_rebind_pending[index][item-items[index]]=0;
        return 1;
    }
    if(op->kind==NR_RESOURCE_DELTA || op->kind==NR_AILMENT_ADD) {
        if(scalar_effects)return -NR_UNSUPPORTED;
        if(op->payload_size==sizeof(nr_rune_proc_action)) {
            int outcome=nr_rune_proc_apply(&actors[index],op);
            return outcome==NR_APPLIED?1:outcome==NR_STALE || outcome==NR_UNSUPPORTED?-outcome:0;
        }
        if(op->payload_size==sizeof(nr_flask_action)) {
            int outcome=nr_flask_apply(&actors[index],op);
            return outcome==NR_APPLIED?1:outcome==NR_STALE || outcome==NR_UNSUPPORTED?-outcome:0;
        }
        if(general_effects){nr_resource_refresh_result resources;if(nr_resources_preflight(&actors[index],&resources)!=NR_APPLIED)return -NR_STALE;}
        nr_property_action action;int result;if(op->payload_size!=sizeof(action))return -NR_UNSUPPORTED;memcpy(&action,op->payload,sizeof(action));
        result=nr_properties_action(&actors[index],&action,op->kind==NR_AILMENT_ADD);
        return result==NR_APPLIED?1:result==NR_STALE || result==NR_UNSUPPORTED?-result:0;
    }
    if(op->kind==NR_EFFECT_REMOVE) {
        actual=source_slot(index,op);if(actual<0)return 1;
        if(!effect_refresh || !effect_verify)return -NR_UNSUPPORTED;
        return slot==(uint32_t)actual && remove_projection((uint32_t)index,slot);
    }
    if(op->kind!=NR_EFFECT_UPSERT || slot>=NR_SLOTS_PER_ACTOR || !decode(op,&plan))return 0;
    if(!effect_support || !effect_refresh || !effect_verify || effect_support(&actors[index],&plan)!=NR_APPLIED)return -NR_UNSUPPORTED;
    p=&projected[index][slot];
    if(p->used && (p->plan.template_id!=plan.template_id || p->plan.source!=plan.source)) {
        if(!remove_projection((uint32_t)index,slot))return 0;
    }
    int lost_resource=general_effects && p->used && nr_general_resource_fields(&p->plan) && !nr_general_resource_fields(&plan);
    nr_feedback_before(op,&actors[index],source_slot(index,op),plan.template_id,plan.fields,plan.count);
    actual=nr_isolated_upsert(&actors[index],slot,plan.template_id,plan.source,plan.fields,plan.count);
    if(actual!=NR_APPLIED){
        nr_production_log_wait("effect_slot_write",actual);
        if(actual==NR_STALE || actual==NR_UNSUPPORTED || actual==NR_FULL)return -actual;
        return 0;
    }
    p=&projected[index][slot];p->used=1;strcpy_s(p->source,128,op->source_key);p->plan=plan;
    actual=effect_refresh(&actors[index],slot,lost_resource?NULL:&plan);
    if(actual!=NR_APPLIED)nr_production_log_wait("effect_slot_refresh",actual);
    return actual==NR_APPLIED?1:0;
}
static int verify(void *unused,const nr_operation *op,const nr_snapshot *before,const nr_snapshot *after) {
    int index=lookup(op),slot;nr_effect_payload plan;unsigned char row[NR_PARAM_SIZE];uint32_t i;
    (void)unused;(void)before;(void)after;if(index<0)return 0;slot=source_slot(index,op);
    if(op->kind==NR_ATTACHMENT_REPLACE) {
        nr_attachment_payload attachment;nr_item_binding *item;int32_t actual[3];
        return attachment_decode(op,&attachment) && (item=item_lookup(index,op,&attachment))!=NULL && attachment_verify &&
            item_snapshot(&actors[index],item,actual)==NR_APPLIED &&
            !memcmp(actual,attachment.after,12) && attachment_verify(&actors[index],item,attachment.after)==NR_APPLIED;
    }
    if(op->kind==NR_RESOURCE_DELTA || op->kind==NR_AILMENT_ADD) {
        if(op->payload_size==sizeof(nr_rune_proc_action))return nr_rune_proc_receipt(&actors[index],op,NULL,0,NULL);
        if(op->payload_size==sizeof(nr_flask_action))return nr_flask_action_receipt(&actors[index],op,NULL,0,NULL);
        nr_property_action action;nr_property_snapshot values;if(op->payload_size!=sizeof(action))return 0;memcpy(&action,op->payload,sizeof(action));
        return action.field<NR_PROPERTY_COUNT && nr_properties_capture(&actors[index],&values)==NR_APPLIED && values.values[action.field].status && values.values[action.field].bits==action.after_bits;
    }
    if(op->kind==NR_EFFECT_REMOVE)return slot<0;
    if(slot<0 || !decode(op,&plan) || nr_isolated_snapshot(&actors[index],(uint32_t)slot,row)!=NR_APPLIED)return 0;
    for(i=0;i<plan.count;i++) {
        uint32_t size=width(plan.fields[i].format);
        if(!size || plan.fields[i].offset>NR_PARAM_SIZE-size || memcmp(row+plan.fields[i].offset,&plan.fields[i].bits,size))return 0;
    }
    if(!effect_verify || effect_verify(&actors[index],(uint32_t)slot,&plan)!=NR_APPLIED){
        nr_production_log_wait("effect_slot_verify",plan.template_id);return 0;
    }
    nr_respawn_bonus(&actors[index],op->source_key,&plan);
    nr_feedback_verified(op,&actors[index],(uint32_t)slot);return 1;
}
static int cleanup(void *unused,uint64_t actor,uint64_t epoch,const char *source,uint32_t slot) {
    uint32_t i;(void)unused;(void)source;
    for(i=0;i<actor_count;i++)if(actors[i].key==actor && actors[i].epoch==epoch) {
        return remove_projection(i,slot);
    }
    return 0;
}
NR_API int nr_live_host_effects_json(uint64_t owner,uint64_t epoch,char *out,uint32_t capacity,uint32_t *size) {
    uint32_t actor,slot,i;int written=1,count=0;
    if(size)*size=0;
    if(!out || !size || capacity<3 || !nr_admitted_thread())return NR_UNSUPPORTED;
    for(actor=0;actor<actor_count;actor++)if(actors[actor].key==owner && actors[actor].epoch==epoch && nr_route_actor_valid(&actors[actor]))break;
    if(actor==actor_count)return NR_STALE;
    out[0]='[';
    for(slot=0;slot<NR_SLOTS_PER_ACTOR;slot++)if(projected[actor][slot].used) {
        unsigned char row[NR_PARAM_SIZE];projection *p=&projected[actor][slot];char escaped[769],consumed[384];uint32_t n=0;int added;
        if(nr_isolated_snapshot(&actors[actor],slot,row)!=NR_APPLIED)
            return nr_route_owned_effect_missing(&actors[actor],slot)?NR_PENDING:NR_STALE;
        for(i=0;p->source[i];i++) {
            unsigned char c=(unsigned char)p->source[i];
            if(c=='"' || c=='\\'){escaped[n++]='\\';escaped[n++]=(char)c;}
            else if(c<32){sprintf_s(escaped+n,sizeof(escaped)-n,"\\u%04x",(unsigned int)c);n+=6;}
            else escaped[n++]=(char)c;
        }escaped[n]=0;
        added=_snprintf_s(out+written,capacity-(uint32_t)written,_TRUNCATE,"%s{\"source_key\":\"%s\",\"native_id\":%d,\"native_source\":%d,\"native_slot\":%u,\"fields\":[",count?",":"",escaped,p->plan.template_id,p->plan.source,slot);
        if(added<0)return NR_FULL;written+=added;
        for(i=0;i<p->plan.count;i++) {
            uint32_t bits=0,bytes=width(p->plan.fields[i].format);
            if(!bytes || p->plan.fields[i].offset>NR_PARAM_SIZE-bytes)return NR_UNSUPPORTED;
            memcpy(&bits,row+p->plan.fields[i].offset,bytes);
            added=_snprintf_s(out+written,capacity-(uint32_t)written,_TRUNCATE,"%s{\"offset\":%u,\"format\":%u,\"bits\":%u}",i?",":"",p->plan.fields[i].offset,p->plan.fields[i].format,bits);
            if(added<0)return NR_FULL;written+=added;
        }
        if(!consumption_json(&actors[actor],slot,&p->plan,consumed))return NR_STALE;
        {char verification[384];if(!verification_json(&actors[actor],slot,&p->plan,verification))return NR_STALE;
        added=_snprintf_s(out+written,capacity-(uint32_t)written,_TRUNCATE,"],\"engine_consumption\":%s%s}",consumed,verification);}
        if(added<0)return NR_FULL;written+=added;count++;
    }
    if((uint32_t)written+2>capacity)return NR_FULL;out[written++]=']';out[written]=0;*size=(uint32_t)written;return NR_APPLIED;
}
NR_API int nr_live_host_bind(const nr_actor_binding *input,uint32_t count,uint32_t proofs) {
    nr_host host={0};uint32_t i;
    if(!input || !count || count>NR_MAX_ACTORS || proofs!=NR_REQUIRED_PROOFS || nr_capabilities())return NR_UNSUPPORTED;
    for(i=0;i<count;i++) {
        if(input[i].game_thread_id!=GetCurrentThreadId() || nr_route_admit(&input[i],proofs)!=NR_APPLIED)return NR_UNSUPPORTED;
    }
    memcpy(actors,input,count*sizeof(*input));actor_count=count;memset(projected,0,sizeof(projected));memset(items,0,sizeof(items));memset(native_rebind_pending,0,sizeof(native_rebind_pending));
    host.abi=NR_ABI;host.proof_flags=proofs;host.game_thread_id=GetCurrentThreadId();host.observe=observe;host.apply=apply;host.verify=verify;host.remove_owned=cleanup;
    return nr_bind(&host);
}
NR_API int nr_live_host_rebind(uint32_t index,const nr_actor_binding *replacement,int destroyed,uint32_t proofs) {
    nr_actor_binding previous;
    if(index>=actor_count || !replacement || replacement->key!=actors[index].key || proofs!=NR_REQUIRED_PROOFS ||
       replacement->game_thread_id!=GetCurrentThreadId())return NR_UNSUPPORTED;
    previous=actors[index];
    if(nr_invalidate_actor_on_phase(previous.key,previous.epoch,destroyed)!=NR_APPLIED)return NR_UNCERTAIN;
    if(nr_route_forget(&previous,destroyed)!=NR_APPLIED)return NR_UNCERTAIN;
    nr_properties_forget(previous.key,previous.epoch);
    memset(projected[index],0,sizeof(projected[index]));
    memset(items[index],0,sizeof(items[index]));
    if(nr_route_admit(replacement,proofs)!=NR_APPLIED)return NR_UNSUPPORTED;
    actors[index]=*replacement;return NR_APPLIED;
}
static void forget_absent_projections(const nr_actor_binding *current) {
    for(uint32_t slot=0;slot<NR_SLOTS_PER_ACTOR;slot++)
        if(projected[0][slot].used && nr_route_slot_empty(current,slot))projected[0][slot].used=0;
}
int nr_live_host_rotate_binding(const nr_actor_binding *replacement,int commit) {
    nr_actor_binding before;if(actor_count!=1 || !replacement)return NR_UNSUPPORTED;before=actors[0];
    if(nr_route_rotate_binding(&before,replacement,0)!=NR_APPLIED || nr_gate_rotate_binding(&before,replacement,0)!=NR_APPLIED)return NR_STALE;
    if(commit) {
        if(nr_gate_rotate_binding(&before,replacement,1)!=NR_APPLIED || nr_route_rotate_binding(&before,replacement,1)!=NR_APPLIED)return NR_UNCERTAIN;
        nr_properties_forget(before.key,before.epoch);actors[0]=*replacement;
        forget_absent_projections(replacement);
        memset(items[0],0,sizeof(items[0]));native_dispatch_ticket=0;native_dispatch_mask=0;
        /* Existing exact owned nodes and their original remaining time stay
         * in place. New binding intents must use the current actor epoch. */
    }
    return NR_APPLIED;
}
int nr_live_host_replace_binding(const nr_actor_binding *replacement,int commit) {
    nr_actor_binding before;if(actor_count!=1 || !replacement)return NR_UNSUPPORTED;before=actors[0];
    if(nr_route_replace_binding(&before,replacement,0)!=NR_APPLIED || nr_gate_rotate_binding(&before,replacement,0)!=NR_APPLIED)return NR_STALE;
    if(commit) {
        if(nr_gate_rotate_binding(&before,replacement,1)!=NR_APPLIED || nr_route_replace_binding(&before,replacement,1)!=NR_APPLIED)return NR_UNCERTAIN;
        nr_properties_forget(before.key,before.epoch);actors[0]=*replacement;
        forget_absent_projections(replacement);
        if(before.container!=replacement->container)memset(projected[0],0,sizeof(projected[0]));
        memset(items[0],0,sizeof(items[0]));native_dispatch_ticket=0;native_dispatch_mask=0;
        memset(native_rebind_pending[0],1,sizeof(native_rebind_pending[0]));
    }
    return NR_APPLIED;
}
NR_API int nr_live_host_attachment_provider(nr_attachment_refresh_fn refresh,nr_attachment_verify_fn verify,uint32_t proofs) {
    if(proofs!=NR_REQUIRED_PROOFS || !refresh || !verify || !actor_count || !nr_route_actor_valid(&actors[0]))return NR_UNSUPPORTED;
    attachment_refresh=refresh;attachment_verify=verify;identity_attachments=0;return NR_PENDING;
}
int nr_live_host_new_run(const nr_actor_binding *replacement) {
    /* Validate the current graph before touching any owned nodes. Replacement
     * abandons stale containers without dereferencing them; a retained current
     * container is cleaned through the existing exact-node removal path. */
    if(nr_live_host_replace_binding(replacement,0)!=NR_APPLIED)return NR_STALE;
    if(nr_live_host_replace_binding(replacement,1)!=NR_APPLIED ||
       nr_invalidate_actor_on_phase(replacement->key,replacement->epoch,0)!=NR_APPLIED ||
       nr_route_forget(replacement,0)!=NR_APPLIED ||
       nr_route_admit(replacement,NR_REQUIRED_PROOFS)!=NR_APPLIED)return NR_UNCERTAIN;
    memset(projected[0],0,sizeof(projected[0]));memset(items[0],0,sizeof(items[0]));
    memset(native_rebind_pending[0],0,sizeof(native_rebind_pending[0]));
    return NR_APPLIED;
}
NR_API int nr_live_host_identity_attachments(const int32_t *ids,uint32_t count,
    const int32_t *legacy,uint32_t legacy_count,uint32_t proofs) {
    uint32_t i,j;int result;
    if(!ids || !count || count>1024 || legacy_count>1024 || (legacy_count && !legacy))return NR_UNSUPPORTED;
    for(i=0;i<count;i++) {if(ids[i]<=0)return NR_UNSUPPORTED;for(j=0;j<i;j++)if(ids[i]==ids[j])return NR_UNSUPPORTED;}
    for(i=0;i<legacy_count;i++)if(legacy[i]<=0)return NR_UNSUPPORTED;
    result=nr_live_host_attachment_provider(identity_verify,identity_verify,proofs);
    if(result!=NR_PENDING)return result;
    memcpy(identity_ids,ids,count*4);if(legacy_count)memcpy(identity_legacy,legacy,legacy_count*4);
    identity_count=count;identity_legacy_count=legacy_count;identity_attachments=1;return NR_PENDING;
}
NR_API int nr_live_host_effect_provider(nr_effect_support_fn supports,nr_effect_refresh_fn refresh,nr_effect_verify_fn verify,uint32_t proofs) {
    if(proofs!=NR_REQUIRED_PROOFS || !supports || !refresh || !verify || !actor_count || !nr_route_actor_valid(&actors[0]))return NR_UNSUPPORTED;
    effect_support=supports;effect_refresh=refresh;effect_verify=verify;scalar_effects=0;return NR_PENDING;
}
int nr_live_host_general_provider(nr_effect_support_fn supports,nr_effect_refresh_fn refresh,nr_effect_verify_fn verify,uint32_t proofs) {
    int result=nr_live_host_effect_provider(supports,refresh,verify,proofs);if(result==NR_PENDING)general_effects=1;return result;
}
NR_API int nr_live_host_scalar_provider(const int32_t physical[3],const int32_t hp[3],uint32_t proofs) {
    uint32_t i,j;int result;
    if(!physical || !hp)return NR_UNSUPPORTED;
    for(i=0;i<3;i++) {
        if(physical[i]<=0 || hp[i]<=0)return NR_UNSUPPORTED;
        for(j=0;j<3;j++)if(physical[i]==hp[j] || (i!=j && (physical[i]==physical[j] || hp[i]==hp[j])))return NR_UNSUPPORTED;
    }
    result=nr_live_host_effect_provider(scalar_support,scalar_refresh,scalar_verify,proofs);
    if(result!=NR_PENDING)return result;
    memcpy(scalar_physical,physical,12);memcpy(scalar_hp,hp,12);scalar_effects=1;return NR_PENDING;
}
NR_API int nr_live_host_hp_provider(const int32_t *templates,uint32_t count,uint32_t proofs) {
    nr_hp_refresh_result state;uint32_t i;
    if(!templates || !count || count>3 || proofs!=NR_REQUIRED_PROOFS || !actor_count ||
       nr_hp_refresh_preflight(&actors[0],&state)!=NR_APPLIED)return NR_UNSUPPORTED;
    for(i=0;i<count;i++)if(templates[i]<=0)return NR_UNSUPPORTED;
    memcpy(hp_templates,templates,count*4);hp_template_count=count;
    return nr_live_host_effect_provider(hp_support,hp_refresh,hp_verify,proofs);
}
NR_API int nr_live_host_bind_item(uint64_t owner,uint64_t epoch,const nr_item_binding *item,uint32_t proofs) {
    uint32_t actor,slot,other;int32_t attach[3];
    if(!item || !item->key || !item->revision || proofs!=NR_REQUIRED_PROOFS)return NR_UNSUPPORTED;
    for(actor=0;actor<actor_count;actor++)if(actors[actor].key==owner && actors[actor].epoch==epoch)break;
    if(actor==actor_count || item_snapshot(&actors[actor],item,attach)!=NR_APPLIED)return NR_STALE;
    for(other=0;other<actor_count;other++)if(other!=actor)
        for(slot=0;slot<NR_SLOTS_PER_ACTOR;slot++)if(items[other][slot].key==item->key)return NR_STALE;
    for(slot=0;slot<NR_SLOTS_PER_ACTOR;slot++)if(items[actor][slot].key==item->key) {
        if(item->revision<=items[actor][slot].revision)return !memcmp(item,&items[actor][slot],sizeof(*item))?NR_ALREADY_APPLIED:NR_STALE;
        items[actor][slot]=*item;return NR_APPLIED;
    }
    for(slot=0;slot<NR_SLOTS_PER_ACTOR;slot++)if(!items[actor][slot].key){items[actor][slot]=*item;return NR_APPLIED;}
    return NR_FULL;
}
NR_API int nr_live_host_forget_item(uint64_t owner,uint64_t epoch,uint64_t item_key) {
    uint32_t actor,slot;
    for(actor=0;actor<actor_count;actor++)if(actors[actor].key==owner && actors[actor].epoch==epoch && nr_route_actor_valid(&actors[actor])) {
        for(slot=0;slot<NR_SLOTS_PER_ACTOR;slot++)if(items[actor][slot].key==item_key){
            memset(&items[actor][slot],0,sizeof(nr_item_binding));native_rebind_pending[actor][slot]=0;return NR_APPLIED;
        }
        return NR_ALREADY_APPLIED;
    }
    return NR_STALE;
}
