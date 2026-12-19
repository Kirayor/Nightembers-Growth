#define NR_BUILD
#include "rune_balance.h"
#include "provider_sources.h"
#include "production_host.h"
#include "scheduler.h"
#include "rune_balance_witnesses.inc"
#include <windows.h>
#include <string.h>
static int copy(void *to,uint64_t at,size_t n) {
    if(at<0x10000 || at>=0x800000000000ULL || n>0x800000000000ULL-at)return 0;
    __try{memcpy(to,(void*)(uintptr_t)at,n);return 1;}__except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
static int capture(void *module,const nr_actor_binding *a,uint32_t *bits,int phase) {
    nr_provider_sources source;nr_actor_source actor,after;nr_production_claim claim;
    uint64_t base=(uint64_t)(uintptr_t)module,root,player,vt,getter,data_vt,again;uint32_t i;int32_t balance,later;unsigned char code[64];
    if(!module || !a || !bits || (phase && !nr_scheduler_on_observed_phase()) || !nr_admitted_thread() || !nr_route_actor_valid(a))return NR_STALE;
    nr_provider_sources_read(&source);
    claim.process_started=source.process_started;claim.steam_id=source.steam_id;claim.actor_key=a->key;claim.actor_epoch=a->epoch;
    if(!source.profile_valid || !source.phase_current || !source.account_status || source.game_mode!=2 ||
       GetTickCount64()-source.uptime_ms>=2500 || source.actor!=(uint64_t)(uintptr_t)a->actor ||
       nr_provider_account_now()!=source.steam_id || nr_production_scope_ready(&claim)!=NR_APPLIED)return NR_STALE;
    for(i=0;i<sizeof(rune_balance_anchors)/sizeof(rune_balance_anchors[0]);i++)
        if(!copy(code,base+rune_balance_anchors[i].rva,rune_balance_anchors[i].size) || memcmp(code,rune_balance_anchors[i].bytes,rune_balance_anchors[i].size))return NR_UNSUPPORTED;
    nr_provider_actor_read(&actor);
    if(!actor.status || actor.epoch!=a->epoch || actor.actor!=(uint64_t)(uintptr_t)a->actor ||
       !copy(&root,base+0x3c078d0,8) || root!=source.game_data || !copy(&player,root+8,8) || player!=source.player_data ||
       !copy(&again,actor.actor+0x5a0,8) || again!=player || !copy(&vt,actor.actor,8) ||
       !copy(&getter,vt+0x190,8) || getter!=base+0x66c6e0 || !copy(&data_vt,player,8) || data_vt!=base+0x2be6e28 ||
       !copy(&balance,player+0x6c,4) || balance<0 || balance>999999999)return NR_STALE;
    /* A balanced reread fences pointer/actor/account replacement in this phase.
     * Never inspect totals70/110, lobbyD0 or a saved previous graph as balance. */
    nr_provider_actor_read(&after);
    if(!after.status || after.epoch!=actor.epoch || after.actor!=actor.actor || after.controller!=actor.controller || after.container!=actor.container ||
       !copy(&again,base+0x3c078d0,8) || again!=root || !copy(&again,root+8,8) || again!=player ||
       !copy(&again,actor.actor+0x5a0,8) || again!=player || !copy(&again,actor.actor,8) || again!=vt ||
       !copy(&again,vt+0x190,8) || again!=getter || !copy(&again,player,8) || again!=data_vt ||
       !copy(&later,player+0x6c,4) || balance!=later || nr_provider_account_now()!=source.steam_id ||
       nr_production_scope_ready(&claim)!=NR_APPLIED)return NR_STALE;
    *bits=(uint32_t)balance;return NR_APPLIED;
}
int nr_rune_balance_capture(void *module,const nr_actor_binding *a,uint32_t *bits){return capture(module,a,bits,1);}
int nr_rune_balance_at_event(void *module,const nr_actor_binding *a,uint32_t *bits){return capture(module,a,bits,0);}
int nr_rune_balance_debit(void *module,const nr_actor_binding *a,int32_t before,int32_t after,int32_t *actual) {
    typedef int32_t (*increment_fn)(void*,int32_t);
    uint64_t player;uint32_t bits;int32_t delta;
    if(!actual || before<2000 || after!=before-2000 || capture(module,a,&bits,0)!=NR_APPLIED || (int32_t)bits!=before ||
       !copy(&player,(uint64_t)(uintptr_t)a->actor+0x5a0,8))return NR_STALE;
    __try{delta=((increment_fn)((unsigned char*)module+0x2098c0))((void*)(uintptr_t)player,-2000);}
    __except(EXCEPTION_EXECUTE_HANDLER){return NR_UNCERTAIN;}
    if(delta!=-2000 || capture(module,a,&bits,0)!=NR_APPLIED || (int32_t)bits!=after)return NR_UNCERTAIN;
    *actual=(int32_t)bits;return NR_APPLIED;
}
