/* Read-only Player near-death updater snapshots. No rescue rule event. */
typedef struct nr_rescue_point {
    uint32_t abi,readable;
    uint64_t actor,world,local_actor,actor_handle,modules,stats,contributor;
    int32_t hp;uint32_t remaining_bits;
    unsigned char state,tier,flag731,flag732,peer_flags[4];
} nr_rescue_point;
typedef char nr_rescue_point_is_80_bytes[(sizeof(nr_rescue_point)==80)?1:-1];
typedef struct nr_rescue_owner_point {
    uint32_t abi,valid;
    uint64_t steam_id,actor,actor_handle,world;
} nr_rescue_owner_point;
static void rescue_snapshot(nr_lineage_record *v,int after) {
    nr_rescue_point p={0};nr_rescue_owner_point owner={0};
    nr_lineage_context *context=after?&v->context_after:&v->context_before;uintptr_t actor=(uintptr_t)v->entry.args[0],again=0;
    unsigned char raw[0x24]={0};uint32_t shift=after?4:0;
    p.abi=2;p.actor=actor;
    if(lineage_read(raw,actor+0x710,sizeof(raw))) {
        p.state=raw[0];memcpy(&p.remaining_bits,raw+4,4);memcpy(&p.contributor,raw+0x18,8);
        p.tier=raw[0x20];p.flag731=raw[0x21];p.flag732=raw[0x22];p.readable|=1;
    }
    if(lineage_read(&p.world,(uintptr_t)lineage_image+expected_lineage_profile.world_rva,8) && p.world &&
       lineage_read(&p.local_actor,(uintptr_t)p.world+0x174e8,8) &&
       lineage_read(&again,(uintptr_t)lineage_image+expected_lineage_profile.world_rva,8) && again==p.world)p.readable|=2;
    if(lineage_read(&p.actor_handle,actor+8,8) && lineage_read(&again,actor+8,8) && again==p.actor_handle)p.readable|=4;
    if(lineage_read(&p.modules,actor+0x1b8,8) && p.modules && lineage_read(&p.stats,(uintptr_t)p.modules,8) && p.stats &&
       lineage_read(&p.hp,(uintptr_t)p.stats+0x140,4) && lineage_read(&again,actor+0x1b8,8) && again==p.modules)p.readable|=8;
    if(lineage_read(p.peer_flags,actor+0x1f8,2) && lineage_read(p.peer_flags+2,actor+0x553,1))p.readable|=16;
    /* Capture the local account at the native call, not at a later IPC poll.
     * Other actors and missing Steam identity never inherit this account. */
    owner.abi=1;
    if((p.readable&7)==7 && p.actor==p.local_actor && (p.state==1 || p.state==2)) {
        owner.steam_id=nr_provider_account_now();
        if(owner.steam_id && nr_provider_account_now()==owner.steam_id &&
           lineage_read(&again,(uintptr_t)p.world+0x174e8,8) && again==p.actor &&
           lineage_read(&again,actor+8,8) && again==p.actor_handle) {
            owner.valid=1;owner.actor=p.actor;owner.actor_handle=p.actor_handle;owner.world=p.world;
        }
    }
    memcpy(context->player_raw,&owner,sizeof(owner));context->readable|=32;
    memcpy(after?v->inventory_after:v->inventory_before,&p,sizeof(p));
    if(p.readable&1)v->readable|=1U<<shift;
}
#include "rescue_window.inc"
