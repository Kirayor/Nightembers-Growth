#define NR_BUILD
#include "provider_sources.h"
#include "scheduler.h"
#include "lifecycle_source.h"
#include "grace_counter_witnesses.inc"
#include <windows.h>
#include <string.h>

static SRWLOCK source_lock=SRWLOCK_INIT;
static unsigned char *image;
static nr_provider_sources state;
static nr_equipment_source equipment;
static SRWLOCK grace_lock=SRWLOCK_INIT;
static nr_grace_counter_packet grace_counter;
static void grace_counter_phase(void);
static void equipment_phase(void);
static uint64_t steam_account(void);
static uint32_t u32(const void *p){uint32_t v;memcpy(&v,p,4);return v;}
static uint64_t u64(const void *p){uint64_t v;memcpy(&v,p,8);return v;}
static int copy(void *out,uint64_t address,size_t size) {
    if(address<0x10000 || address>=0x800000000000ULL || size>0x800000000000ULL-address)return 0;
    __try {memcpy(out,(const void*)(uintptr_t)address,size);return 1;}
    __except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
static int anchor(uint32_t rva,const unsigned char *bytes,size_t n) {
    unsigned char actual[64];return n<=sizeof(actual) && copy(actual,(uint64_t)(uintptr_t)image+rva,n) && !memcmp(actual,bytes,n);
}
void nr_provider_begin(void *module) {
    FILETIME a,b,c,d;ULARGE_INTEGER stamp;IMAGE_DOS_HEADER dos;IMAGE_NT_HEADERS64 pe;
    static const unsigned char rarity[]={0x0f,0xb6,0x80,0x40,0x02,0x00,0x00,0x2a,0x45,0xe0,0x02,0x45,0xd0};
    static const unsigned char base[]={0xb8,0x1f,0x85,0xeb,0x51,0x41,0xf7,0xe6,0xc1,0xea,0x05,0x44,0x6b,0xfa,0x64};
    static const unsigned char reinforce[]={0x0f,0xbf,0xab,0xda,0x00,0x00,0x00,0x2b,0xe8,0x41,0x03,0xee};
    static const unsigned char lookup[]={0x45,0x33,0xc0,0x41,0x8d,0x50,0x04,0xe8,0xb7,0x4b,0xff,0xff};
    AcquireSRWLockExclusive(&source_lock);memset(&state,0,sizeof(state));memset(&equipment,0,sizeof(equipment));state.abi=1;image=module;
    if(GetProcessTimes(GetCurrentProcess(),&a,&b,&c,&d)){stamp.LowPart=a.dwLowDateTime;stamp.HighPart=a.dwHighDateTime;state.process_started=stamp.QuadPart;}
    state.steam_id=steam_account();state.account_status=state.steam_id?1U:0U;
    if(image && copy(&dos,(uint64_t)(uintptr_t)image,sizeof(dos)) && dos.e_magic==IMAGE_DOS_SIGNATURE && dos.e_lfanew>0 && dos.e_lfanew<0x100000 &&
       copy(&pe,(uint64_t)(uintptr_t)image+dos.e_lfanew,sizeof(pe)) && pe.Signature==IMAGE_NT_SIGNATURE &&
       pe.FileHeader.Machine==IMAGE_FILE_MACHINE_AMD64 && pe.FileHeader.TimeDateStamp==0x69e0dc2a && pe.OptionalHeader.SizeOfImage==0x7c5d600 &&
       anchor(0x6a4e32,rarity,sizeof(rarity)) && anchor(0xea7ff1,base,sizeof(base)) &&
       anchor(0xea814a,reinforce,sizeof(reinforce)) && anchor(0xea9abd,lookup,sizeof(lookup)))state.profile_valid=1;
    ReleaseSRWLockExclusive(&source_lock);
}
/* Read the actual loaded PARAM row, including its sorted lookup and the exact
 * format-dependent row offsets used by EA7FC0/EA9A60. No native accessor call. */
static uint64_t param_row(uint32_t table,uint32_t id) {
    uint64_t repo=0,a=0,b=0,data=0,index,row=0,offset=0,again=0;unsigned char prefix[16],head[48],entry[8],record[24];
    uint32_t count,format,slot,lo=0,hi,mid=0,found=0;int32_t index_offset;
    if((table!=0 && table!=4 && table!=15 && table!=84 && table!=158 && table!=185) || !copy(&repo,(uint64_t)(uintptr_t)image+0x3c28880,8) || !repo ||
       !copy(&count,repo+0x80+(size_t)table*72,4) || !count || count>8 ||
       !copy(&a,repo+0x88+(size_t)table*72,8) || !copy(&b,a+0x80,8) || !copy(&data,b+0x80,8) ||
       !copy(prefix,data-16,16) || !copy(head,data,48))return 0;
    memcpy(&index_offset,prefix,4);count=u32(prefix+4);format=head[0x2d]&0x7f;
    if(index_offset<0x30 || index_offset>0x4000000 || !count || count>65536 || format<2 || format>5)return 0;
    index=data+(((uint64_t)index_offset+15U) & ~15ULL);hi=count;
    while(lo<hi) {
        mid=lo+(hi-lo)/2;if(!copy(entry,index+(size_t)mid*8,8))return 0;
        if(u32(entry)==id){found=1;break;}
        if(u32(entry)<id)lo=mid+1;else hi=mid;
    }
    if(!found)return 0;slot=u32(entry+4);if(slot>=count)return 0;
    if(format==2) {if(!copy(record,data+0x30+(size_t)slot*12,12))return 0;offset=u32(record+4);}
    else if((format==4 || (format==5 && (head[0x2d]&0x80))) && (head[0x2e]&2)) {
        if(!copy(record,data+0x40+(size_t)slot*24,24))return 0;offset=u64(record+8);
    } else {if(!copy(record,data+0x40+(size_t)slot*12,12))return 0;offset=u32(record+4);}
    if(u32(record)!=id || offset<0x30 || offset>0x4000000 || !copy(&again,b+0x80,8) || again!=data)return 0;
    row=data+offset;
    if(!copy(record,index+(size_t)mid*8,8) || u32(record)!=id || u32(record+4)!=slot ||
       !copy(&again,(uint64_t)(uintptr_t)image+0x3c28880,8) || again!=repo)return 0;
    return row;
}
int nr_provider_quality(uint32_t definition,nr_weapon_quality *out) {
    uint64_t weapon,reinforce;unsigned char row[0x241],again[0x241];int16_t type;uint32_t delta,rarity;
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->definition=definition;
    if(!nr_scheduler_on_observed_phase() || !state.profile_valid || definition>=0x10000000)return NR_UNSUPPORTED;
    /* This quotient and formula are the game's EA7FF1 / EA814A / 6A4E32
     * implementation, not an assumption that all ID+1 changes mean quality. */
    out->base_definition=definition/100*100;delta=definition-out->base_definition;
    weapon=param_row(0,out->base_definition);if(!weapon || !copy(row,weapon,sizeof(row)))return NR_STALE;
    memcpy(&type,row+0xda,2);if(type<0 || (uint32_t)type+delta>INT32_MAX)return NR_UNSUPPORTED;
    out->reinforce_row=(uint32_t)type+delta;reinforce=param_row(4,out->reinforce_row);
    if(!reinforce || !copy(again,weapon,sizeof(again)) || memcmp(row,again,sizeof(row)))return NR_STALE;
    rarity=(uint8_t)(row[0x240]+delta);out->base_rarity=row[0x240];out->rarity=rarity;
    if(rarity>3)return NR_UNSUPPORTED;out->status=1;return NR_APPLIED;
}
static uint64_t steam_account(void) {
    typedef void *(*user_fn)(void);typedef uint64_t (*id_fn)(void*);
    HMODULE steam=GetModuleHandleW(L"steam_api64.dll");user_fn user;id_fn get_id;void *self;uint64_t id,again;
    if(!steam)return 0;
    user=(user_fn)(uintptr_t)GetProcAddress(steam,"SteamAPI_SteamUser_v021");
    get_id=(id_fn)(uintptr_t)GetProcAddress(steam,"SteamAPI_ISteamUser_GetSteamID");
    if(!user || !get_id)return 0;
    __try {self=user();if(!self)return 0;id=get_id(self);again=get_id(self);}
    __except(EXCEPTION_EXECUTE_HANDLER){return 0;}
    /* Local client individual ID; no online-login requirement or network call. */
    if(id!=again || !(uint32_t)id || (id>>56)!=1 || ((id>>52)&15)!=1 || ((id>>32)&0xfffff)!=1)return 0;
    return id;
}
int nr_provider_weapon_metadata(uint32_t definition,int32_t custom_id,nr_weapon_metadata *out) {
    uint64_t row;unsigned char again[0x244];
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->custom_id=custom_id;out->base_definition=definition/100*100;
    if(!nr_scheduler_on_observed_phase() || !state.profile_valid)return NR_UNSUPPORTED;
    row=param_row(0,out->base_definition);
    if(!row || !copy(out->weapon,row,sizeof(out->weapon)) || !copy(again,row,sizeof(out->weapon)) || memcmp(again,out->weapon,sizeof(out->weapon)))return NR_STALE;
    out->status=1;
    /* Repository name/ID registry: EquipParamCustomWeapon=158.
     * Table 84 and item+1C belong to SwordArtsParam, not custom weapons. */
    if(custom_id<0 || !anchor(0x39b4628,(const unsigned char[]){0x9e,0,0,0,0,0,0,0},8))return NR_APPLIED;
    row=param_row(158,(uint32_t)custom_id);
    if(row && copy(out->custom,row,sizeof(out->custom)) && copy(again,row,sizeof(out->custom)) && !memcmp(again,out->custom,sizeof(out->custom)))out->custom_status=1;
    return NR_APPLIED;
}
/* The two test profiles reserve their own placement aliases. */
int nr_provider_starter_parry_blessing(void) {
    int32_t attachment=0;
    if(!nr_scheduler_on_observed_phase() || !state.profile_valid)return 0;
    uint64_t row=param_row(0,30750000);
    return row && copy(&attachment,row+0x29c,4) && attachment==-1 &&
           (param_row(158,94700000)!=0 || param_row(158,94500000)!=0);
}
int nr_provider_parry_weapon(uint32_t definition,int32_t override,int32_t *base_skill,uint16_t *weapon_type) {
    uint64_t row;unsigned char raw[0x244],again[0x244];int32_t skill;
    if(!base_skill || !weapon_type || !state.profile_valid || definition>=0x10000000)return NR_UNSUPPORTED;
    row=param_row(0,definition/100*100);
    if(!row || !copy(raw,row,sizeof(raw)) || !copy(again,row,sizeof(again)) || memcmp(raw,again,sizeof(raw)))return NR_STALE;
    memcpy(base_skill,raw+0x198,4);memcpy(weapon_type,raw+0x1a6,2);
    skill=override>=0?override:*base_skill;
    if(skill<0 || !param_row(84,(uint32_t)skill))return NR_STALE;
    return NR_APPLIED;
}
int nr_provider_effect_row(int32_t id,uint64_t *address,unsigned char out[1024]) {
    uint64_t row;unsigned char again[1024];
    if(!address || !out)return NR_UNSUPPORTED;*address=0;
    if(!state.profile_valid || id<0 || !anchor(0xea1846,(const unsigned char[]){0x45,0x33,0xc0,0x41,0x8d,0x50,0x0f},7))return NR_UNSUPPORTED;
    row=param_row(15,(uint32_t)id);
    if(!row || !copy(out,row,1024) || !copy(again,row,1024) || memcmp(out,again,1024))return NR_STALE;
    *address=row;return NR_APPLIED;
}
int nr_provider_attachment_row(int32_t id,uint32_t size,unsigned char *out) {
    uint64_t row;unsigned char again[256];
    /* E6E150 -> E6E430 selects AttachEffectParam, repository table B9. */
    if(!out || size<36 || size>sizeof(again) || id<0 || !state.profile_valid ||
       !anchor(0xe6e48d,(const unsigned char[]){0x45,0x33,0xc0,0xba,0xb9,0,0,0},8))return NR_UNSUPPORTED;
    row=param_row(185,(uint32_t)id);
    return row && copy(out,row,size) && copy(again,row,size) && !memcmp(out,again,size)?NR_APPLIED:NR_STALE;
}
NR_API void nr_provider_phase(void) {
    uint64_t root=0,player=0,world=0,actor=0,again=0;unsigned char mode=0,phase=0;int admitted;
    admitted=nr_scheduler_on_observed_phase();
    AcquireSRWLockExclusive(&source_lock);state.uptime_ms=GetTickCount64();state.phase_current=0;state.session_status=0;
    state.steam_id=steam_account();state.account_status=state.steam_id?1U:0U;
    if(!state.profile_valid)goto done;
    if(!copy(&root,(uint64_t)(uintptr_t)image+0x3c078d0,8) || !copy(&player,root+8,8) || !player ||
       !copy(&world,(uint64_t)(uintptr_t)image+0x3c0f0a8,8) || !copy(&actor,world+0x174e8,8) || !actor ||
       !copy(&mode,root+0xd8,1) || !copy(&phase,root+0xde,1) ||
       !copy(&again,(uint64_t)(uintptr_t)image+0x3c078d0,8) || again!=root)goto done;
    state.game_data=root;state.player_data=player;state.actor=actor;state.game_mode=mode;state.play_phase=phase;state.phase_current=(uint32_t)admitted;
    /* GameDataMan::UpdatePlayPhase's field is observable. It is NOT a saved
     * campaign UUID, so account+mode/phase is deliberately not a session key. */
done:ReleaseSRWLockExclusive(&source_lock);equipment_phase();grace_counter_phase();
}
NR_API int nr_provider_sources_read(nr_provider_sources *out) {
    if(!out)return NR_UNSUPPORTED;AcquireSRWLockShared(&source_lock);*out=state;out->abi=1;ReleaseSRWLockShared(&source_lock);return NR_APPLIED;
}
uint64_t nr_provider_account_now(void) {return steam_account();}

static void grace_counter_phase(void) {
    nr_grace_counter_packet out={0};nr_provider_sources source;nr_actor_source actor;nr_lifecycle_packet life;
    uint64_t root=0,stats=0,again=0;uint32_t i;unsigned char active=0,later_active=0;int32_t count=0,later_count=0;
    out.abi=1;out.read_ms=GetTickCount64();out.reason=1;
    (void)nr_provider_sources_read(&source);out.process_started=source.process_started;out.steam_id=source.steam_id;
    if(!source.profile_valid)goto done;
    for(i=0;i<sizeof(grace_counter_anchors)/sizeof(grace_counter_anchors[0]);i++)
        if(!anchor(grace_counter_anchors[i].rva,grace_counter_anchors[i].bytes,grace_counter_anchors[i].size))goto done;
    out.available=1;out.reason=2;
    if(!nr_scheduler_on_observed_phase() || !nr_admitted_thread() || !source.phase_current || !source.account_status)goto done;
    (void)nr_provider_actor_read(&actor);(void)nr_lifecycle_read(UINT64_MAX,&life);
    out.actor_epoch=actor.epoch;out.provider_epoch=life.epoch;out.reason=3;
    if(!actor.status || actor.actor!=source.actor || !life.source_enabled || !life.tracking || life.source_lost || !life.current_readable ||
       life.process_started!=source.process_started || life.steam_id!=source.steam_id || nr_provider_account_now()!=source.steam_id)goto done;
    out.reason=4;
    if(!copy(&root,(uint64_t)(uintptr_t)image+0x3c078d0,8) || root!=source.game_data ||
       !copy(&stats,root+0x40,8) || !copy(&active,stats+0x8e0,1) || !copy(&count,stats+0x4c,4) ||
       !copy(&later_active,stats+0x8e0,1) || !copy(&later_count,stats+0x4c,4) || active!=later_active || count!=later_count ||
       !copy(&again,root+0x40,8) || again!=stats || !copy(&again,(uint64_t)(uintptr_t)image+0x3c078d0,8) || again!=root)goto done;
    out.game_data_root=root;out.statistics_data=stats;out.reason=5;
    if(active>1 || count<0)goto done;
    out.active=active;out.team_opened=count;out.readable=1;out.reason=active?0U:6U;
done:AcquireSRWLockExclusive(&grace_lock);grace_counter=out;ReleaseSRWLockExclusive(&grace_lock);
}
NR_API int nr_provider_grace_counter_read(nr_grace_counter_packet *out) {
    nr_actor_source actor;nr_lifecycle_packet life;uint64_t root=0,stats=0;
    if(!out)return NR_UNSUPPORTED;
    AcquireSRWLockShared(&grace_lock);*out=grace_counter;ReleaseSRWLockShared(&grace_lock);out->abi=1;
    out->semantic_ready=out->reserved=0;out->reserved2=0;
    if(!out->readable)return NR_APPLIED;
    if(GetTickCount64()-out->read_ms>=2500){out->readable=0;out->reason=7;return NR_APPLIED;}
    (void)nr_provider_actor_read(&actor);(void)nr_lifecycle_read(UINT64_MAX,&life);
    if(!actor.status || actor.epoch!=out->actor_epoch || nr_provider_account_now()!=out->steam_id ||
       !life.tracking || life.source_lost || !life.current_readable || life.epoch!=out->provider_epoch ||
       life.process_started!=out->process_started || life.steam_id!=out->steam_id){out->readable=0;out->reason=8;return NR_APPLIED;}
    if(!copy(&root,(uint64_t)(uintptr_t)image+0x3c078d0,8) || root!=out->game_data_root ||
       !copy(&stats,root+0x40,8) || stats!=out->statistics_data){out->readable=0;out->reason=9;}
    return NR_APPLIED;
}

static uint64_t last_actor,last_controller,last_container,last_handles,actor_epoch;

/* A respawn may keep the actor pointers while clearing its effect list. */
void nr_provider_invalidate_effect_binding(uint64_t actor,uint64_t epoch) {
    AcquireSRWLockExclusive(&source_lock);
    if(last_actor==actor && actor_epoch==epoch)last_actor=0;
    ReleaseSRWLockExclusive(&source_lock);
}
NR_API int nr_provider_actor_read(nr_actor_source *out) {
    static const unsigned char owner_path[]={0x4c,0x8b,0xcf,0x4c,0x8b,0x87,0x90,0x01,0x00,0x00,0x48,0x8b,0x97,0x70,0x06,0x00,0x00,0x48,0x8b,0xc8,0xe8,0xfb,0xf8,0xe9,0xff,0xeb,0x03,0x48,0x8b,0xc6,0x48,0x89,0x87,0x30,0x06,0x00,0x00};
    static const unsigned char base_ctor[]={0x48,0x8d,0x05,0x29,0xcf,0x70,0x02,0x4c,0x89,0x41,0x08,0x48,0x89,0x01,0x33,0xc0,0x48,0x89,0x41,0x18,0x89,0x41,0x20,0x48,0x8b,0xc1,0x48,0x89,0x51,0x10,0xc3};
    static const unsigned char final_ctor[]={0x48,0x8d,0x05,0x0d,0x97,0x70,0x02,0x48,0x89,0x07,0x48,0x89,0x5f,0x28};
    uint64_t root=0,world=0,actor=0,controller=0,container=0,handles=0,again=0,header[7],later[7];
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;out->read_ms=GetTickCount64();out->reason=1;
    AcquireSRWLockExclusive(&source_lock);
    if(!state.profile_valid || !anchor(0x67277c,owner_path,sizeof(owner_path)) || !anchor(0x50e7c0,base_ctor,sizeof(base_ctor)) || !anchor(0x5120b4,final_ctor,sizeof(final_ctor)))goto done;
    out->profile_valid=1;out->reason=2;
    /* Actual constructor: actor+630 owns the controller; +190 is its effect
     * container, +670 its handle array. This is an exact backlink graph, not
     * an address scan, and does not admit a host/thread or establish a player. */
    if(!copy(&root,(uint64_t)(uintptr_t)image+0x3c078d0,8) || !root ||
       !copy(&world,(uint64_t)(uintptr_t)image+0x3c0f0a8,8) || !copy(&actor,world+0x174e8,8) || !actor ||
       !copy(&controller,actor+0x630,8) || !copy(&container,actor+0x190,8) || !copy(&handles,actor+0x670,8) ||
       !controller || !container || !handles || !copy(header,controller,sizeof(header)))goto done;
    out->reason=3;
    if(header[0]!=(uint64_t)(uintptr_t)image+0x2c1b7c8 || header[1]!=actor || header[2]!=container || header[5]!=handles)goto done;
    if(!copy(later,controller,sizeof(later)) || memcmp(header,later,sizeof(header)) ||
       !copy(&again,actor+0x630,8) || again!=controller || !copy(&again,actor+0x190,8) || again!=container ||
       !copy(&again,actor+0x670,8) || again!=handles || !copy(&again,world+0x174e8,8) || again!=actor ||
       !copy(&again,(uint64_t)(uintptr_t)image+0x3c078d0,8) || again!=root)goto done;
    if(last_actor!=actor || last_controller!=controller || last_container!=container || last_handles!=handles){actor_epoch++;last_actor=actor;last_controller=controller;last_container=container;last_handles=handles;}
    out->epoch=actor_epoch;out->game_data=root;out->actor=actor;out->controller=controller;out->container=container;out->handles=handles;
    memcpy(out->controller_raw,header,sizeof(header));out->status=1;out->reason=0;
done:
    if(!out->status){last_actor=last_controller=last_container=last_handles=0;}
    ReleaseSRWLockExclusive(&source_lock);return NR_APPLIED;
}
static int equipment_capture(nr_equipment_source *result) {
    nr_actor_source actor,again;nr_equipment_source out={0};uint64_t table=0,flags=0,data=0,module=0,vt=0,later=0;
    uint32_t count=0,selection[2],handles[6],slotmap[6]={0,2,4,1,3,5},checkmap[6],i;unsigned char bits[6];int32_t hp[2],hp_again[2];
    static const unsigned char equip_path[]={0x41,0x8b,0xac,0xbf,0xa8,0xb7,0xc1,0x02,0x48,0x8b,0x4b,0x28,0x83,0xff,0x03,0xba,0xfe,0xff,0xff,0xff,0x72,0x05,0xba,0xff,0xff,0xff,0xff,0xe8,0x5a,0xeb,0xe6,0xff,0x33,0xff,0x3b,0xe8,0x0f,0x94,0xc1,0x48,0x8b,0x43,0x30,0x41,0x88,0x0c,0x06};
    out.abi=1;out.read_ms=GetTickCount64();out.reason=1;
    if(!anchor(0x5126a6,equip_path,sizeof(equip_path)) ||
       !anchor(0x5127c4,(const unsigned char[]){0x4c,0x8b,0x4b,0x18,0x43,0x89,0x34,0xb1},8) ||
       !anchor(0x381249,(const unsigned char[]){0x33,0xd2,0xe8,0x10,0xc5,0x14,0x00,0x44,0x8b,0xc0,0x45,0x03,0xc0},13) ||
       !anchor(0x3812c6,(const unsigned char[]){0xba,0x01,0,0,0,0xe8,0x90,0xc4,0x14,0,0x44,0x8d,0x04,0x45,0x01,0,0,0},18) ||
       !anchor(0x4cd79e,(const unsigned char[]){0x8b,0x44,0x99,0x04},4) ||
       !copy(checkmap,(uint64_t)(uintptr_t)image+0x2c1b7a8,sizeof(checkmap)) || memcmp(slotmap,checkmap,sizeof(slotmap)))goto done;
    (void)nr_provider_actor_read(&actor);if(!actor.status)goto done;out.reason=2;
    if(!copy(&table,actor.controller+0x18,8) || !copy(&count,actor.controller+0x20,4) || count<6 || count>32 ||
       !copy(&flags,actor.controller+0x30,8) || !copy(selection,actor.handles+4,8) || selection[0]>2 || selection[1]>2 ||
       !copy(out.handles,table,sizeof(out.handles)) || !copy(out.flags,flags,6))goto done;
    for(i=0;i<6;i++)if(out.flags[i]!=(unsigned char)(slotmap[i]==selection[i<3?0:1]*2+(i<3?0:1)))goto done;
    if(!copy(handles,table,sizeof(handles)) || memcmp(handles,out.handles,sizeof(handles)) ||
       !copy(bits,flags,6) || memcmp(bits,out.flags,6) || !copy(checkmap,actor.handles+4,8) || memcmp(checkmap,selection,8) ||
       !copy(&later,actor.controller+0x18,8) || later!=table || !copy(&later,actor.controller+0x30,8) || later!=flags)goto done;
    (void)nr_provider_actor_read(&again);if(!again.status || again.epoch!=actor.epoch || again.actor!=actor.actor)goto done;
    out.actor=actor.actor;out.actor_epoch=actor.epoch;out.status=1;out.reason=0;
    out.selected_slots[0]=selection[0];out.selected_slots[1]=selection[1]+3;
    out.selected[0]=out.handles[out.selected_slots[0]];out.selected[1]=out.handles[out.selected_slots[1]];
    /* Named GetHpRate -> wrapper -> actor data module -> signed current/max. */
    if(anchor(0x3146e0,(const unsigned char[]){0x48,0x8b,0x49,0x08,0xe9,0x37,0x6b,0xff,0xff},9) &&
       anchor(0x30b294,(const unsigned char[]){0x48,0x8b,0x80,0xb8,0x01,0,0,0x48,0x8b,0x08,0x48,0x83,0xc4,0x20,0x5f,0xe9,0x38,0xbb,0x11,0},20) &&
       anchor(0x426de0,(const unsigned char[]){0x66,0x0f,0x6e,0x81,0x40,0x01,0,0,0x66,0x0f,0x6e,0x89,0x44,0x01,0,0,0x0f,0x5b,0xc0,0x0f,0x5b,0xc9,0xf3,0x0f,0x5e,0xc1,0xc3},27) &&
       copy(&data,actor.actor+0x1b8,8) && copy(&module,data,8) && copy(&vt,module,8) && vt &&
       copy(hp,module+0x140,8) && hp[0]>=0 && hp[1]>0 && hp[0]<=hp[1] && copy(hp_again,module+0x140,8) && !memcmp(hp,hp_again,8) &&
       copy(&later,actor.actor+0x1b8,8) && later==data && copy(&later,data,8) && later==module && copy(&later,module,8) && later==vt) {
        out.hp_status=1;out.hp=hp[0];out.max_hp=hp[1];
    }
done:*result=out;return out.status?NR_APPLIED:NR_UNSUPPORTED;
}
static void equipment_phase(void) {
    nr_equipment_source out={0};
    if(nr_scheduler_on_observed_phase())(void)equipment_capture(&out);
    AcquireSRWLockExclusive(&source_lock);equipment=out;ReleaseSRWLockExclusive(&source_lock);
}
int nr_provider_equipment_at_event(nr_equipment_source *out) {
    if(!out)return NR_UNSUPPORTED;
    return equipment_capture(out);
}
NR_API int nr_provider_equipment_read(nr_equipment_source *out) {
    if(!out)return NR_UNSUPPORTED;AcquireSRWLockShared(&source_lock);*out=equipment;out->abi=1;ReleaseSRWLockShared(&source_lock);return NR_APPLIED;
}
