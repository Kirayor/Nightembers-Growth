#define NE_DUAL_BASELINE 1
#define NR_BUILD
#include "flask_source.h"
#include "rune_proc.h"
#include "growth_hud.h"
#include "transfer_source.h"
#include "binding_rotation.h"
#include "lifecycle_source.h"
#include "production_host.h"
#include "live_host.h"
#include "scheduler.h"
#include "creation_receipts.h"
#include "launch_origin.h"
#include "kill_marker.h"
#include "general_effects.h"
#include "native_ordinary.h"
#include "combo_source.h"
#include "backlash_source.h"
#include <windows.h>
#include <string.h>
#include <ctype.h>

static SRWLOCK lock=SRWLOCK_INIT;
static nr_production_profile policy;
static nr_production_status published,working;
static nr_production_claim journal;
static nr_production_claim pending_journal;
static uint64_t bound_lifecycle_epoch,bound_boundary_generation;
static uint64_t bound_sandbox_sequence;
static uint64_t bound_fresh_call,pending_generation;
static nr_actor_binding actor;
static nr_launch_origin origin;
static nr_current_items page;
static int enabled,bound,providers,stopped,origin_valid,origin_sandbox,bound_sandbox;
static uint32_t cursor;
#include "respawn_resources.inc"
static uint64_t resource_retry_ms;
static int lifecycle_scope(nr_lifecycle_packet*,uint64_t*,int);
static int fresh_expedition(nr_lifecycle_packet *life,uint64_t *generation) {
    nr_creation_stream stream;
    if(!bound || !lifecycle_scope(life,generation,0) || life->epoch!=bound_lifecycle_epoch ||
       *generation<=bound_boundary_generation || life->process_started!=journal.process_started || life->steam_id!=journal.steam_id)return 0;
    nr_creation_stream_read(&stream);
    return stream.process_started==life->process_started && !stream.capacity_lost && stream.fresh_call_id>bound_fresh_call;
}

/* ME3's generated attachment configuration is bounded TOML. Only its simple
 * canonical scalar lines are accepted here. More elaborate syntax refuses
 * this candidate; Python's general parser remains the lifecycle authority. */
static char *trim(char *s) {
    char *end;while(*s && isspace((unsigned char)*s))s++;end=s+strlen(s);
    while(end>s && isspace((unsigned char)end[-1]))*--end=0;return s;
}
static int quoted(const char *text,char *out,size_t capacity) {
    char quote=*text++;size_t n=0;if(quote!='\'' && quote!='"')return 0;
    while(*text && *text!=quote) {
        char ch=*text++;
        if(quote=='"' && ch=='\\') {ch=*text++;if(ch!='\\' && ch!='"')return 0;}
        if(n+1>=capacity)return 0;out[n++]=ch;
    }
    if(*text++!=quote)return 0;while(isspace((unsigned char)*text))text++;
    if(*text && *text!='#')return 0;out[n]=0;return 1;
}
static int explicit_savefile(const char *name) {
    const unsigned char *p=(const unsigned char*)name;size_t size=strlen(name);
    if(!size || name[0]==' ' || name[size-1]==' ' || name[size-1]=='.')return 0;
    for(;*p;p++)if(*p<32 || strchr("\\/:*?\"<>|",*p))return 0;
    return 1;
}
/* Rewards and its FXR companion are named entries in the standalone
 * profile. Compare the configured path with the already-loaded module. */
static int loaded_module_path(const wchar_t *name,const char *configured) {
    HMODULE module=GetModuleHandleW(name);wchar_t wide[NR_ORIGIN_PATH];char path[NR_ORIGIN_PATH*3],*p;
    DWORD length;
    if(!module)return 0;
    length=GetModuleFileNameW(module,wide,NR_ORIGIN_PATH);
    if(!length || length>=NR_ORIGIN_PATH ||
       !WideCharToMultiByte(CP_UTF8,0,wide,-1,path,sizeof(path),NULL,NULL))return 0;
    for(p=path;*p;p++)if(*p=='\\')*p='/';
    return !_stricmp(path,configured);
}
static int offline_origin(uint64_t started) {
    static char text[NR_ORIGIN_CONFIG+1],actual[NR_ORIGIN_PATH*3],redirected[NR_ORIGIN_PATH*3],value[NR_ORIGIN_PATH*3],save_name[NR_ORIGIN_PATH*3];
    nr_redirector_origin redirector;char *line,*next,*key,*equals;
    uint32_t natives=0,paths=0;int critical_path=0,restricted=0;int section=0,game=0,mode=0,online=0,save=0,own=0,redirectors=0,rewards=0,fxr=0,seamless=0;
    if(origin_valid)return 1;
    nr_origin_read(&origin);
    if(origin.status!=1 || origin.process_started!=started || !origin.config_size || origin.config_size>NR_ORIGIN_CONFIG)return 0;
    if(!WideCharToMultiByte(CP_UTF8,0,origin.self_module,-1,actual,sizeof(actual),NULL,NULL))return 0;
    for(line=actual;*line;line++)if(*line=='\\')*line='/';
    redirected[0]=0;nr_redirector_read(&redirector);
    if(redirector.status==1 && redirector.process_started==started &&
       WideCharToMultiByte(CP_UTF8,0,redirector.module,-1,redirected,sizeof(redirected),NULL,NULL))
        for(line=redirected;*line;line++)if(*line=='\\')*line='/';
    memcpy(text,origin.config,origin.config_size);text[origin.config_size]=0;line=text;
    while(line && *line) {
        next=strchr(line,'\n');if(next)*next++=0;key=trim(line);
        if(!*key || *key=='#'){line=next;continue;}
        if(*key=='[') {
            critical_path=restricted=0;
            if(!strcmp(key,"[[natives]]") || !strcmp(key,"[[early_natives]]")){natives++;section=1;}
            else section=2;
            line=next;continue;
        }
        equals=strchr(key,'=');if(!equals)return 0;*equals++=0;key=trim(key);equals=trim(equals);
        if(!section && !strcmp(key,"game")){if(game++ || !quoted(equals,value,sizeof(value)) || (strcmp(value,"nr") && strcmp(value,"nightreign")))return 0;}
        else if(!section && !strcmp(key,"start_online")){
            if(mode++ || (strcmp(equals,"false") && strcmp(equals,"true")))return 0;online=!strcmp(equals,"true");
        } else if(!section && !strcmp(key,"savefile")){
            if(save++ || !quoted(equals,save_name,sizeof(save_name)))return 0;
        } else if(section==1 && !strcmp(key,"path")) {
            char *p;if(!quoted(equals,value,sizeof(value)))return 0;paths++;
            for(p=value;*p;p++)if(*p=='\\')*p='/';
            critical_path=1;
            if(!_stricmp(value,actual))own++;
            else if(online && redirected[0] && !_stricmp(value,redirected))redirectors++;
            else if(online && loaded_module_path(L"nrsc.dll",value))seamless++;
            else if(loaded_module_path(L"NightembersRewards.dll",value))rewards++;
            else if(loaded_module_path(L"custom_drop_fxrs.dll",value))fxr++;
            else {
                const char *base=strrchr(value,'/');
                base=base?base+1:value;
                if(!_stricmp(base,"Nightembers.dll") || !_stricmp(base,"nightembers_runtime_gate.dll") ||
                   (online && (!_stricmp(base,"cl_server_redirector.dll") || !_stricmp(base,"nrsc.dll"))))return 0;
                critical_path=0;
            }
        } else if(section==1 && ((!strcmp(key,"enabled") && strcmp(equals,"true")) || !strcmp(key,"initializer")))restricted=1;
        if(critical_path && restricted)return 0;
        line=next;
    }
    origin_valid=game==1 && mode==1 && save==1 && paths==natives && own==1 &&
        rewards<=1 && fxr<=1 &&
        explicit_savefile(save_name) &&
        (!online || (!seamless && redirectors==1));
    if(origin_valid)origin_sandbox=!online && !strcmp(save_name,"NightembersArenaLab.sl2");return origin_valid;
}
void nr_production_log_wait(const char *step,int result);
/* Initial test equipment has no loot descriptor. Use the same item update and
 * cache rebuild as reinforcement; the following inventory scan registers it. */
int nr_seed_starting_shield(uint64_t actor_ptr,uint64_t actor_epoch,uint64_t run_id,void *item,uint32_t handle) {
    const int32_t empty[3]={-1,-1,-1},blessing[3]={9801204,-1,-1};
    if(!bound || !providers || stopped || !nr_scheduler_on_observed_phase() ||
       actor.actor!=(void*)(uintptr_t)actor_ptr || actor.epoch!=actor_epoch ||
       !run_id || run_id!=bound_fresh_call)return NR_STALE;
    int status=nr_attachment_candidate_owned(&actor,item,handle,30750000,empty,blessing);
    if(status==NR_PENDING)nr_production_log_wait("starter_shield_item_rebuilt_9801204",status);
    return status;
}
static const char *provider_stage;
static int provider_result;
static void note_provider_wait(const char *stage,int result) {
    if(provider_stage!=stage || provider_result!=result) {
        nr_production_log_wait(stage,result);
        provider_stage=stage;provider_result=result;
    }
}
static int flask_current;
static void publish(uint32_t reason,int ready) {

    working.abi=1;working.enabled=(uint32_t)enabled;working.ready=(uint32_t)ready;working.reason=reason;
    working.read_ms=GetTickCount64();nr_route_row_usage(&working.rows_used,&working.row_capacity);
    working.effects_size=0;working.effects_status=NR_UNSUPPORTED;
    if(ready)working.effects_status=(uint32_t)nr_live_host_effects_json(actor.key,actor.epoch,working.effects,sizeof(working.effects),&working.effects_size);
    if(ready)respawn_effects(&actor,working.effects_status);
    if(ready && working.effects_status!=NR_APPLIED){
        if(working.effects_status==NR_PENDING){
            nr_provider_invalidate_effect_binding((uint64_t)(uintptr_t)actor.actor,actor.epoch);
            note_provider_wait("revival_effect_disappeared",NR_PENDING);
        }else note_provider_wait("active_effect_readback",(int)working.effects_status);
        ready=0;working.ready=0;working.reason=NR_PROD_FAILED;
    }else if(ready)provider_stage=NULL;
    /* A pending item blocks writes, not an already armed observer of this actor. */
    if(!ready && !stopped && reason==NR_PROD_WAIT_ITEMS)nr_marker_items_pending(&actor);
    else nr_marker_set_ready(ready);
    nr_flask_set_ready(ready && flask_current==1);
    nr_rune_proc_set_ready(ready);
    nr_combo_set_ready(ready);
    nr_backlash_set_ready(ready);
    if(stopped)nr_transfer_set_ready(0);
    if(!ready)(void)nr_scheduler_revoke();
    AcquireSRWLockExclusive(&lock);published=working;ReleaseSRWLockExclusive(&lock);
}
int nr_production_begin(void *module,const nr_production_profile *input) {
    uint32_t i,j;(void)module;
    if(enabled || !input || input->magic!=NR_PRODUCTION_MAGIC || input->abi!=1 || input->image_size!=0x7c5d600 ||
       input->pe_timestamp!=0x69e0dc2a || input->row_capacity<128 || input->row_capacity>4096 ||
       !input->identity_count || input->identity_count>1024 || input->legacy_count>1024 || !input->range_count || input->range_count>512)return NR_UNSUPPORTED;
    for(i=0;i<input->identity_count;i++)if(input->identity_ids[i]<=0)return NR_UNSUPPORTED;
    for(i=0;i<input->legacy_count;i++)if(input->legacy_ids[i]<=0)return NR_UNSUPPORTED;
    for(i=0;i<input->range_count;i++) {
        if(input->legacy_ranges[i][0]<=0 || input->legacy_ranges[i][0]>input->legacy_ranges[i][1])return NR_UNSUPPORTED;
        for(j=0;j<3;j++)if((input->legacy_ranges[i][0]<=input->physical[j] && input->physical[j]<=input->legacy_ranges[i][1]) ||
           (input->legacy_ranges[i][0]<=input->hp[j] && input->hp[j]<=input->legacy_ranges[i][1]))return NR_UNSUPPORTED;
    }
    if(nr_route_immutable_rows(input->row_capacity)!=NR_APPLIED)return NR_UNSUPPORTED;
    policy=*input;enabled=1;publish(NR_PROD_WAIT_PHASE,0);return NR_PENDING;
}
NR_API int nr_production_journal(const nr_production_claim *claim) {
    nr_provider_sources source;nr_actor_source current;nr_lifecycle_packet life;uint64_t generation=0;int fresh;
    if(!enabled || !claim || !claim->actor_key || !claim->actor_epoch)return NR_UNSUPPORTED;
    nr_provider_sources_read(&source);nr_provider_actor_read(&current);
    if(!source.account_status || claim->process_started!=source.process_started || claim->steam_id!=source.steam_id ||
       !current.status || claim->actor_epoch!=current.epoch)return NR_STALE;
    fresh=fresh_expedition(&life,&generation);
    AcquireSRWLockExclusive(&lock);
    if(journal.actor_key && memcmp(&journal,claim,sizeof(journal))) {
        /* The journal assigns monotonically increasing actor keys across
         * runs; a delayed claim from any older run cannot reopen execution. */
        if(fresh && claim->actor_key>journal.actor_key && claim->actor_epoch>=journal.actor_epoch) {
            pending_journal=*claim;pending_generation=generation;ReleaseSRWLockExclusive(&lock);return NR_PENDING;
        }
        if(!bound || journal.process_started!=claim->process_started || journal.steam_id!=claim->steam_id || claim->actor_epoch<=journal.actor_epoch ||
           (pending_journal.actor_key && (claim->actor_epoch<pending_journal.actor_epoch ||
            (claim->actor_epoch==pending_journal.actor_epoch && memcmp(&pending_journal,claim,sizeof(*claim)))))){ReleaseSRWLockExclusive(&lock);return NR_STALE;}
        pending_journal=*claim;ReleaseSRWLockExclusive(&lock);return NR_PENDING;
    }
    journal=*claim;ReleaseSRWLockExclusive(&lock);return NR_PENDING;
}
NR_API int nr_production_read(nr_production_status *out) {
    if(!out)return NR_UNSUPPORTED;AcquireSRWLockShared(&lock);*out=published;ReleaseSRWLockShared(&lock);out->abi=1;return NR_APPLIED;
}
int nr_production_scope_ready(const nr_production_claim *claim) {
    int result=NR_STALE;if(!claim)return NR_UNSUPPORTED;
    AcquireSRWLockShared(&lock);
    if(working.ready && working.proof_flags==63 && GetTickCount64()-working.read_ms<2500 &&
       working.process_started==claim->process_started && working.actor_key==claim->actor_key &&
       working.actor_epoch==claim->actor_epoch && working.steam_id==claim->steam_id)result=NR_APPLIED;
    ReleaseSRWLockShared(&lock);return result;
}
static int lifecycle_scope(nr_lifecycle_packet *life,uint64_t *generation,int sandbox) {
    uint64_t before=nr_lifecycle_boundary_generation();nr_lifecycle_read(UINT64_MAX,life);*generation=nr_lifecycle_boundary_generation();
    return before==*generation && life->source_enabled && life->tracking && !life->source_lost && life->current_readable &&
        (sandbox?(life->current_mode==0 && life->current_phase==5):life->current_mode==2);
}
static int start_next_expedition(const nr_actor_source *current) {
    nr_lifecycle_packet life;nr_creation_stream stream;nr_capture_status capture;
    nr_actor_binding replacement;nr_production_claim next;uint64_t generation,pending;int result;
    if(!fresh_expedition(&life,&generation))return NR_PROD_SCOPE_CHANGED;
    AcquireSRWLockShared(&lock);next=pending_journal;pending=pending_generation;ReleaseSRWLockShared(&lock);
    if(pending!=generation || next.actor_key<=actor.key || next.actor_epoch!=current->epoch ||
       next.process_started!=life.process_started || next.steam_id!=life.steam_id)return NR_PROD_SCOPE_CHANGED;
    nr_hook_capture_status(&capture);if(capture.pending)return NR_PROD_WAIT_PROVIDERS;
    replacement=actor;replacement.key=next.actor_key;replacement.epoch=next.actor_epoch;
    replacement.actor=(void*)(uintptr_t)current->actor;replacement.controller=(void*)(uintptr_t)current->controller;
    replacement.container=(void*)(uintptr_t)current->container;
    result=nr_live_host_new_run(&replacement);
    if(result!=NR_APPLIED){if(result==NR_UNCERTAIN)stopped=1;return NR_PROD_WAIT_PROVIDERS;}
    if(nr_marker_new_run(&replacement)!=NR_APPLIED || nr_combo_new_run(&replacement)!=NR_APPLIED ||
       nr_backlash_new_run(&replacement)!=NR_APPLIED || nr_rune_proc_new_run(&replacement)!=NR_APPLIED) {
        stopped=1;return NR_PROD_FAILED;
    }
    nr_flask_new_run();nr_transfer_new_run();nr_hud_new_run();
    memset(&recovery,0,sizeof(recovery));
    actor=replacement;providers=0;cursor=0;memset(&working,0,sizeof(working));
    working.process_started=life.process_started;working.steam_id=life.steam_id;
    bound_lifecycle_epoch=life.epoch;bound_boundary_generation=generation;bound_sandbox=0;
    nr_creation_stream_read(&stream);bound_fresh_call=stream.fresh_call_id;
    AcquireSRWLockExclusive(&lock);journal=next;memset(&pending_journal,0,sizeof(pending_journal));pending_generation=0;ReleaseSRWLockExclusive(&lock);
    return NR_PROD_READY;
}
static int rotate_current_binding(const nr_provider_sources *source,const nr_actor_source *current) {
    nr_production_claim next;nr_actor_binding replacement;nr_lifecycle_packet life;nr_capture_status capture;uint64_t generation;int rebuilt;
    AcquireSRWLockShared(&lock);next=pending_journal;ReleaseSRWLockShared(&lock);
    if(!next.actor_key || next.process_started!=source->process_started || next.steam_id!=source->steam_id || next.actor_epoch!=current->epoch)return NR_PROD_WAIT_JOURNAL;
    if(!bound_lifecycle_epoch || !lifecycle_scope(&life,&generation,bound_sandbox) || life.epoch!=bound_lifecycle_epoch || generation!=bound_boundary_generation ||
       life.process_started!=source->process_started || life.steam_id!=source->steam_id)return NR_PROD_SCOPE_CHANGED;
    replacement=actor;replacement.key=next.actor_key;replacement.epoch=next.actor_epoch;
    replacement.actor=(void*)(uintptr_t)current->actor;replacement.controller=(void*)(uintptr_t)current->controller;replacement.container=(void*)(uintptr_t)current->container;
    rebuilt=replacement.actor!=actor.actor || replacement.controller!=actor.controller || replacement.container!=actor.container;
    /* A new graph gets new output, not old node pointers. Require an actual
     * still-current consumed incarnation in its independently read inventory. */
    if(rebuilt && nr_creation_rebuilt_actor_evidence(current->actor)!=NR_APPLIED)return NR_PROD_SCOPE_CHANGED;
    nr_hook_capture_status(&capture);
    if(capture.pending){note_provider_wait("revival_capture_pending",NR_PENDING);return NR_PROD_WAIT_PROVIDERS;}
    int result=rebuilt?nr_live_host_replace_binding(&replacement,0):nr_live_host_rotate_binding(&replacement,0);
    if(result!=NR_APPLIED){note_provider_wait("revival_actor_slots",result);return NR_PROD_WAIT_PROVIDERS;}
    result=nr_marker_rotate_binding(&actor,&replacement,0);
    if(result!=NR_APPLIED){note_provider_wait("revival_marker",result);return NR_PROD_WAIT_PROVIDERS;}
    result=nr_flask_rotate_binding(&actor,&replacement,0);
    if(result!=NR_APPLIED){note_provider_wait("revival_flask",result);return NR_PROD_WAIT_PROVIDERS;}
    result=nr_transfer_rotate_binding(&actor,&replacement,0);
    if(result!=NR_APPLIED){note_provider_wait("revival_transfer",result);return NR_PROD_WAIT_PROVIDERS;}
    result=nr_hud_rotate_binding(&actor,&replacement,0);
    if(result!=NR_APPLIED){note_provider_wait("revival_hud",result);return NR_PROD_WAIT_PROVIDERS;}
    result=nr_combo_rotate_binding(&actor,&replacement,0);
    if(result!=NR_APPLIED){note_provider_wait("revival_combo",result);return NR_PROD_WAIT_PROVIDERS;}
    result=nr_backlash_rotate_binding(&actor,&replacement,0);
    if(result!=NR_APPLIED){note_provider_wait("revival_backlash",result);return NR_PROD_WAIT_PROVIDERS;}
    result=nr_rune_proc_rotate_binding(&actor,&replacement,0);
    if(result!=NR_APPLIED){note_provider_wait("revival_rune_proc",result);return NR_PROD_WAIT_PROVIDERS;}
    if((rebuilt?nr_live_host_replace_binding(&replacement,1):nr_live_host_rotate_binding(&replacement,1))!=NR_APPLIED || nr_marker_rotate_binding(&actor,&replacement,1)!=NR_APPLIED ||
       nr_flask_rotate_binding(&actor,&replacement,1)!=NR_APPLIED || nr_transfer_rotate_binding(&actor,&replacement,1)!=NR_APPLIED ||
       nr_hud_rotate_binding(&actor,&replacement,1)!=NR_APPLIED || nr_combo_rotate_binding(&actor,&replacement,1)!=NR_APPLIED || nr_backlash_rotate_binding(&actor,&replacement,1)!=NR_APPLIED || nr_rune_proc_rotate_binding(&actor,&replacement,1)!=NR_APPLIED){stopped=1;return NR_PROD_FAILED;}
    respawn_rotate(&actor,&replacement);
    actor=replacement;providers=0;cursor=0;working.item_count=0;memset(working.items,0,sizeof(working.items));
    if(bound_sandbox)bound_sandbox_sequence=life.last_sequence;
    AcquireSRWLockExclusive(&lock);journal=next;memset(&pending_journal,0,sizeof(pending_journal));ReleaseSRWLockExclusive(&lock);
    return NR_PROD_READY;
}
#include "manager_items.inc"
void nr_production_phase(void) {
    nr_provider_sources source;nr_actor_source current;nr_equipment_source equipment;nr_scheduler_observation phase;
    nr_production_claim claim;nr_hp_refresh_result hp;uint32_t i,removed=0,proofs=0;int result,new_run=0;
    if(!enabled)return;
    if(stopped){publish(NR_PROD_SCOPE_CHANGED,0);return;}
    nr_scheduler_read(&phase);
    if(!nr_scheduler_on_observed_phase() || phase.invocations<3 || !phase.group_matches || phase.thread_changes || phase.canceled || phase.thread!=GetCurrentThreadId()) {publish(NR_PROD_WAIT_PHASE,0);return;}
    proofs|=NR_THREAD_VERIFIED;
    nr_provider_sources_read(&source);nr_provider_actor_read(&current);nr_provider_equipment_read(&equipment);
    working.process_started=source.process_started;working.steam_id=source.steam_id;
    if(!offline_origin(source.process_started)){publish(NR_PROD_WAIT_ORIGIN,0);return;}
    if(bound && source.account_status && source.steam_id!=journal.steam_id){stopped=1;publish(NR_PROD_SCOPE_CHANGED,0);return;}
    if(!source.profile_valid || !source.phase_current || !source.account_status){publish(NR_PROD_WAIT_ACCOUNT,0);return;}
    if(!bound) {
        nr_lifecycle_packet life;nr_creation_stream stream;uint64_t generation;int valid=lifecycle_scope(&life,&generation,0);
        bound_sandbox=0;
        /* Other explicit offline saves require an actual expedition. Mode0
         * remains restricted to ArenaLab plus Python's exact sandbox proof. */
        if(!valid && origin_sandbox && lifecycle_scope(&life,&generation,1)){bound_sandbox=1;valid=1;}
        if(!valid){publish(NR_PROD_SCOPE_CHANGED,0);return;}
        bound_lifecycle_epoch=life.epoch;bound_boundary_generation=generation;bound_sandbox_sequence=life.last_sequence;
        nr_creation_stream_read(&stream);bound_fresh_call=stream.fresh_call_id;
    }
    if(bound && bound_lifecycle_epoch) {
        nr_lifecycle_packet life;uint64_t generation;int valid=lifecycle_scope(&life,&generation,bound_sandbox);
        /* A real end/start invalidates an existing binding even when the
         * physical actor graph and provider epoch remain continuously readable. */
        if(life.epoch!=bound_lifecycle_epoch || life.process_started!=source.process_started || life.steam_id!=source.steam_id) {
            stopped=1;publish(NR_PROD_SCOPE_CHANGED,0);return;
        }
        if(generation!=bound_boundary_generation) {
            publish(NR_PROD_SCOPE_CHANGED,0);nr_transfer_set_ready(0);
            if(!fresh_expedition(&life,&generation))return;
            new_run=1;
        }
        if(!valid && !new_run){publish(NR_PROD_SCOPE_CHANGED,0);return;}
        /* A later mode0 load is not automatic scene authorization, even if
         * its actor is still readable. Only a newer admitted actor claim
         * can reach the retained-incarnation replacement path below. */
        if(!new_run && bound_sandbox && life.last_sequence!=bound_sandbox_sequence && current.epoch<=actor.epoch) {
            publish(NR_PROD_SCOPE_CHANGED,0);return;
        }
    }
    respawn_observe(&actor,&equipment,!bound || new_run);
    /* HP zero alone does not prove final death or an ended expedition.
     * Pause until fresh matching actor/equipment data is alive again, then
     * revalidate the existing scope and items. A new expedition requires its
     * own start receipt and a new run-scoped actor claim. */
    if(!current.status || !equipment.status || !equipment.hp_status || equipment.hp<=0 ||
       (equipment.actor!=current.actor || equipment.actor_epoch!=current.epoch) || GetTickCount64()-equipment.read_ms>1000) {publish(NR_PROD_WAIT_ACTOR,0);return;}
    if(new_run){result=start_next_expedition(&current);if(result!=NR_PROD_READY){publish((uint32_t)result,0);return;}}
    if(bound && (actor.actor!=(void*)(uintptr_t)current.actor || actor.epoch!=current.epoch)) {
        result=rotate_current_binding(&source,&current);if(result!=NR_PROD_READY){publish((uint32_t)result,0);return;}
    }
    proofs|=NR_ACTOR_VERIFIED;
    AcquireSRWLockShared(&lock);claim=journal;ReleaseSRWLockShared(&lock);
    if(!claim.actor_key || claim.process_started!=source.process_started || claim.actor_epoch!=current.epoch || claim.steam_id!=source.steam_id) {publish(NR_PROD_WAIT_JOURNAL,0);return;}
    actor.key=claim.actor_key;actor.epoch=current.epoch;actor.actor=(void*)(uintptr_t)current.actor;
    actor.controller=(void*)(uintptr_t)current.controller;actor.container=(void*)(uintptr_t)current.container;actor.game_thread_id=GetCurrentThreadId();
    working.actor_key=actor.key;working.actor_epoch=actor.epoch;
    if(nr_route_sandbox_source(&actor,&working.native_source)!=NR_APPLIED){publish(NR_PROD_FAILED,0);return;}
    proofs|=NR_ABI_VERIFIED|NR_ACTOR_ISOLATED;
    result=nr_route_sandbox_legacy(&actor,policy.legacy_ranges,policy.range_count,&removed);working.legacy_removed+=removed;
    if(result!=NR_APPLIED){if(result==NR_UNCERTAIN)stopped=1;publish(NR_PROD_WAIT_LEGACY,0);return;}
    proofs|=NR_LEGACY_SUPPRESSED;
    if(!bound) {
        for(i=0;i<3;i++)if(nr_route_template_absent(&actor,policy.physical[i])!=NR_APPLIED || nr_route_template_absent(&actor,policy.hp[i])!=NR_APPLIED) {publish(NR_PROD_WAIT_TEMPLATES,0);return;}
        /* Getter/cache postflight is implemented by the concrete providers;
         * the gate still requires each actual operation's successful readback. */
        proofs|=NR_READBACK_VERIFIED;working.proof_flags=proofs;
        if((result=nr_live_host_bind(&actor,1,proofs))!=NR_APPLIED){note_provider_wait("actor_binding",result);publish(NR_PROD_WAIT_PROVIDERS,0);return;}bound=1;
    }
    proofs|=NR_READBACK_VERIFIED;working.proof_flags=proofs;
    if(!providers) {
        if(nr_native_ordinary_enabled() && (result=nr_native_ordinary_bind())!=NR_PENDING){note_provider_wait("ordinary_binding",result);publish(NR_PROD_WAIT_PROVIDERS,0);return;}
        if((result=nr_live_host_identity_attachments(policy.identity_ids,policy.identity_count,policy.legacy_ids,policy.legacy_count,proofs))!=NR_PENDING){note_provider_wait("weapon_identity",result);publish(NR_PROD_WAIT_PROVIDERS,0);return;}
        if(nr_general_enabled()) {
            resource_retry_ms=GetTickCount64();
            if((result=nr_general_bind(&actor,proofs))!=NR_PENDING){note_provider_wait("general_binding",result);publish(NR_PROD_WAIT_PROVIDERS,0);return;}
        } else if(nr_live_host_scalar_provider(policy.physical,policy.hp,proofs)!=NR_PENDING || nr_hp_refresh_preflight(&actor,&hp)!=NR_APPLIED ||
            (hp.max_hp!=hp.expected_max_hp && nr_hp_refresh_clamped(&actor,&hp)!=NR_APPLIED)){publish(NR_PROD_WAIT_PROVIDERS,0);return;}
        providers=1;
    }
    /* A transient resource read failure must not disarm growth or the HUD.
     * Retry a rejected preflight only; never replay a possibly committed write. */
    if(resource_retry_ms && GetTickCount64()>=resource_retry_ms) {
        nr_resource_refresh_result resources;
        result=nr_resources_refresh_clamped(&actor,&resources);
        resource_retry_ms=(result==NR_UNSUPPORTED || result==NR_STALE)?GetTickCount64()+1000:0;
        if(result!=NR_APPLIED)nr_production_log_wait("resource_refresh_isolated",result);
    }
    respawn_tick(&actor,&equipment,source.player_data);
    if(!refresh_items(current.actor,proofs)){publish(NR_PROD_WAIT_ITEMS,0);return;}
    if((result=nr_marker_phase(&actor,source.process_started,source.steam_id))!=NR_APPLIED){note_provider_wait("growth_listener",result);publish(NR_PROD_WAIT_PROVIDERS,0);return;}
    result=nr_flask_phase(&actor,source.process_started,source.steam_id);
    if(result!=NR_APPLIED && flask_current!= -1)note_provider_wait("flask_listener",result);
    flask_current=result==NR_APPLIED?1:-1;
    (void)nr_combo_phase(&actor,source.process_started,source.steam_id);
    (void)nr_backlash_phase(&actor,source.process_started,source.steam_id);
    (void)nr_rune_proc_phase(&actor,source.process_started,source.steam_id);
    (void)nr_hud_bind(&actor,source.process_started,source.steam_id);
    (void)nr_transfer_bind(&actor,source.process_started,source.steam_id);
    nr_route_row_usage(&working.rows_used,&working.row_capacity);
    if(working.rows_used==working.row_capacity){nr_capacity_refuse_pending();publish(NR_PROD_ROW_CAPACITY,0);return;}
    if(nr_scheduler_admit(GetCurrentThreadId(),proofs,phase.first_uptime_ms)!=NR_PENDING){publish(NR_PROD_WAIT_PHASE,0);return;}
    publish(NR_PROD_READY,1);
}
