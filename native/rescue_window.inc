/* Called under the lineage lock. Preserve the original 1->2 call ID.
 * A later state-2 sample can confirm HP, never an unrelated respawn. */
static int rescue_changed(nr_lineage_record *v) {
    static nr_lineage_record pending;
    static int waiting;
    nr_rescue_point b,a;
    nr_rescue_owner_point pre,post,owner;
    if(v->state!=NR_CALL_RETURNED)return 1;
    memcpy(&b,v->inventory_before,sizeof(b)); memcpy(&a,v->inventory_after,sizeof(a));
    memcpy(&pre,v->context_before.player_raw,sizeof(pre));
    memcpy(&post,v->context_after.player_raw,sizeof(post));
    int changed=!(b.readable&a.readable&1) || b.state!=a.state;
    if(waiting && (v->return_ms<pending.return_ms || v->return_ms-pending.return_ms>1500))waiting=0;
    if(!pre.valid || pre.actor!=b.actor || pre.actor!=b.local_actor)return changed;
    if(b.state==1 && a.state==2){
        waiting=0;
        if(post.valid && !memcmp(&pre,&post,sizeof(pre)) && (b.readable&8) &&
           (!(a.readable&8) || a.hp<=0 || a.hp<=b.hp)){
            pending=*v; waiting=1;
            return 0;
        }
        return 1;
    }
    if(!waiting)return changed;
    memcpy(&owner,pending.context_before.player_raw,sizeof(owner));
    if(b.state!=2 || memcmp(&owner,&pre,sizeof(pre))){waiting=0;return changed;}
    nr_rescue_point start;
    memcpy(&start,pending.inventory_before,sizeof(start));
    int before_ok=(b.readable&8) && b.hp>0 && b.hp>start.hp;
    int after_ok=a.state==2 && post.valid && !memcmp(&owner,&post,sizeof(owner)) &&
                 (a.readable&8) && a.hp>0 && a.hp>start.hp;
    if(before_ok || after_ok){
        pending.return_ms=v->return_ms;
        pending.context_after=before_ok?v->context_before:v->context_after;
        memcpy(pending.inventory_after,before_ok?v->inventory_before:v->inventory_after,sizeof(a));
        pending.readable|=16;
        *v=pending; waiting=0;return 1;
    }
    if(changed)waiting=0;
    return changed;
}
