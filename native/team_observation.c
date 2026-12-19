#define NR_BUILD
#include "team_observation.h"
#include "provider_sources.h"
#include <windows.h>
#include <string.h>
#include "team_observation_witnesses.inc"

typedef void *(*steam_iface)(void);
typedef struct played_game {uint64_t game;uint32_t ip;uint16_t game_port,query_port;uint64_t lobby;} played_game;
typedef unsigned char (*played_fn)(void*,uint64_t,played_game*);
typedef int (*member_count_fn)(void*,uint64_t);
typedef uint64_t (*member_fn)(void*,uint64_t,int);
typedef const char *(*member_data_fn)(void*,uint64_t,uint64_t,const char*);
typedef void (*set_data_fn)(void*,uint64_t,const char*,const char*);
typedef uint32_t (*server_time_fn)(void*);
#define STEAM_PROC(type,name) ((type)(uintptr_t)GetProcAddress(dll,name))
void nr_rescue_lobby(uint64_t expected_lobby,uint64_t game_session,const char *value,nr_rescue_exchange *out) {
    const char *key="ne_growth_rescue_v1";
    HMODULE dll=GetModuleHandleW(L"steam_api64.dll");uint64_t self=nr_provider_account_now();
    memset(out,0,sizeof(*out));if(!dll || !self)return;
    steam_iface f=STEAM_PROC(steam_iface,"SteamAPI_SteamFriends_v017"),m=STEAM_PROC(steam_iface,"SteamAPI_SteamMatchmaking_v009"),u=STEAM_PROC(steam_iface,"SteamAPI_SteamUtils_v010");
    played_fn played=STEAM_PROC(played_fn,"SteamAPI_ISteamFriends_GetFriendGamePlayed");
    member_count_fn count=STEAM_PROC(member_count_fn,"SteamAPI_ISteamMatchmaking_GetNumLobbyMembers");
    member_fn member=STEAM_PROC(member_fn,"SteamAPI_ISteamMatchmaking_GetLobbyMemberByIndex");
    member_data_fn read=STEAM_PROC(member_data_fn,"SteamAPI_ISteamMatchmaking_GetLobbyMemberData");
    set_data_fn write=STEAM_PROC(set_data_fn,"SteamAPI_ISteamMatchmaking_SetLobbyMemberData");
    server_time_fn server=STEAM_PROC(server_time_fn,"SteamAPI_ISteamUtils_GetServerRealTime");
    if(!f || !m || !u || !played || !count || !member || !read || !write || !server)return;
    void *friends=f(),*match=m(),*utils=u();if(!friends || !match || !utils)return;
    played_game info={0};(void)played(friends,self,&info);
    uint64_t candidates[2]={info.lobby,game_session};
    for(int c=0;c<2;c++){
        uint64_t lobby=candidates[c];if(!lobby || ((lobby>>52)&15)!=8)continue;
        int n=count(match,lobby),local=-1;if(n<2 || n>3)continue;
        for(int i=0;i<n;i++){out->accounts[i]=member(match,lobby,i);if(out->accounts[i]==self)local=i;}
        if(local<0)continue;
        out->lobby=lobby;out->count=(uint32_t)n;out->server_time=server(utils);
        for(int i=0;i<n;i++){
            const char *v=read(match,lobby,out->accounts[i],key);
            if(v && strnlen_s(v,sizeof(out->values[i]))<sizeof(out->values[i]))strcpy_s(out->values[i],sizeof(out->values[i]),v);
        }
        if(value[0] && expected_lobby==lobby && strcmp(out->values[local],value))write(match,lobby,key,value);
        return;
    }
}

static SRWLOCK lock=SRWLOCK_INIT;
static uint64_t base,process_started;
static int copy(void *out,uint64_t address,size_t size) {
    if(address<0x10000 || address>=0x800000000000ULL || size>0x800000000000ULL-address)return 0;
    __try {memcpy(out,(const void*)(uintptr_t)address,size);return 1;}
    __except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
NR_API void nr_team_observation_begin(void *image) {
    FILETIME a,b,c,d;ULARGE_INTEGER stamp;
    AcquireSRWLockExclusive(&lock);base=(uint64_t)(uintptr_t)image;process_started=0;
    if(GetProcessTimes(GetCurrentProcess(),&a,&b,&c,&d)){stamp.LowPart=a.dwLowDateTime;stamp.HighPart=a.dwHighDateTime;process_started=stamp.QuadPart;}
    ReleaseSRWLockExclusive(&lock);
}
static int header(uint64_t image,nr_team_observation *p) {
    return copy(&p->network,image+0x3c21ec8,8) && copy(&p->identity,p->network+0x60,8) &&
        copy(&p->local_key,p->identity+0xcb0,8) && copy(&p->begin,p->network+0x78,8) && copy(&p->end,p->network+0x80,8) &&
        copy(&p->online,image+0x3c17248,8) && copy(&p->online_inner,p->online+0x10,8) && copy(&p->session_id,p->online_inner+0x78,8);
}
static int member(uint64_t address,nr_team_member_observation *p) {
    return copy(&p->key,address+0x10,8) && copy(&p->player_index,address+0xd0,4) &&
        copy(&p->record_id,address+0xd4,4) && copy(p->flags,address+0xe0,6);
}
NR_API int nr_team_observation_read(nr_team_observation *out) {
    uint64_t image,started,span;uint32_t i;IMAGE_DOS_HEADER dos;IMAGE_NT_HEADERS64 pe;
    unsigned char bytes[64];nr_team_observation again={0};
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));out->abi=1;out->read_ms=GetTickCount64();out->reason=1;
    AcquireSRWLockShared(&lock);image=base;started=process_started;ReleaseSRWLockShared(&lock);
    out->process_started=started;out->steam_id=nr_provider_account_now();
    if(!image || !copy(&dos,image,sizeof(dos)) || dos.e_magic!=IMAGE_DOS_SIGNATURE || dos.e_lfanew<=0 || dos.e_lfanew>0x100000 ||
       !copy(&pe,image+dos.e_lfanew,sizeof(pe)) || pe.Signature!=IMAGE_NT_SIGNATURE || pe.FileHeader.Machine!=IMAGE_FILE_MACHINE_AMD64 ||
       pe.FileHeader.TimeDateStamp!=0x69e0dc2a || pe.OptionalHeader.SizeOfImage!=0x7c5d600)return NR_APPLIED;
    for(i=0;i<sizeof(team_observation_anchors)/sizeof(team_observation_anchors[0]);i++)
        if(!copy(bytes,image+team_observation_anchors[i].rva,team_observation_anchors[i].size) ||
           memcmp(bytes,team_observation_anchors[i].bytes,team_observation_anchors[i].size))return NR_APPLIED;
    out->available=1;out->reason=2;
    if(!out->steam_id || !header(image,out))return NR_APPLIED;
    out->reason=3;
    if(out->end<out->begin)return NR_APPLIED;
    span=out->end-out->begin;
    if(span>NR_TEAM_OBSERVATION_CAPACITY*0xf0ULL || span%0xf0 || (span && out->begin<0x10000))return NR_APPLIED;
    out->count=(uint32_t)(span/0xf0);out->reason=4;
    for(i=0;i<out->count;i++)if(!member(out->begin+(uint64_t)i*0xf0,&out->members[i]))goto invalid;
    /* No game accessor, lock acquisition or network call on the IPC thread.
     * Re-read the identity fields to reject an observed transition. */
    for(i=0;i<out->count;i++)if(!member(out->begin+(uint64_t)i*0xf0,&again.members[i]))goto invalid;
    if(!header(image,&again) || memcmp(&out->network,&again.network,8*8) ||
       memcmp(out->members,again.members,sizeof(out->members)) || nr_provider_account_now()!=out->steam_id)goto invalid;
    out->readable=1;out->reason=0;return NR_APPLIED;
invalid:
    out->count=0;memset(out->members,0,sizeof(out->members));return NR_APPLIED;
}
