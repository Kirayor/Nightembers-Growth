/* For native serialization only, never grants ownership or authorizes a write.
 * Missing from the next census is expected on drop. Same-index replacements
 * invalidate the prior generation, including when not yet mapped. */
typedef struct recent_transfer {
    uint64_t actor,actor_epoch,steam,creation_epoch,read_ms;
    nr_marker_item identity;
} recent_transfer;
static recent_transfer recent_transfers[4096];

static void remember_transfer(const nr_inventory_observation_packet *h,const nr_marker_item *id) {
    uint32_t slot=id->handle&0xffff;
    if(!h->valid || slot>=4096)return;
    recent_transfer *v=recent_transfers+slot;
    if(!id->creation_id || !id->domain_key || !id->domain_revision){
        v->read_ms=0;return;
    }
    v->actor=h->actor;v->actor_epoch=h->actor_epoch;v->steam=h->steam_id;
    v->creation_epoch=h->creation_epoch;v->read_ms=h->read_ms;v->identity=*id;
}
static int recall_transfer(uint64_t actor,uint64_t actor_epoch,uint64_t steam,uint32_t handle,
        uint64_t now,nr_marker_item *out,uint64_t *source_epoch) {
    uint32_t slot=handle&0xffff;
    if(slot>=4096)return 0;
    const recent_transfer *v=recent_transfers+slot;
    if(!v->read_ms || now-v->read_ms>=1000 || v->actor!=actor || v->actor_epoch!=actor_epoch ||
       v->steam!=steam || v->identity.handle!=handle)return 0;
    *out=v->identity;*source_epoch=v->creation_epoch;return 1;
}
