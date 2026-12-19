/* Raw facts from the original 4367F0 frame, never a verified growth event. */
typedef struct nr_parry_point {
    uint32_t abi,readable;
    uint64_t module,target,source,packet,reaction,local,target_handle;
    uint32_t packet_kind,reaction_flags,reaction_kind;
    int32_t target_hp;
} nr_parry_point;
typedef char nr_parry_point_is_80_bytes[(sizeof(nr_parry_point)==80)?1:-1];
/* Raw selected equipment at the event, not proof of which skill caused it.
 * These offsets are shared with provider_sources.c's equipment reader. */
typedef struct nr_parry_source_point {
    uint32_t abi,readable;
    uint64_t source,source_handle,controller,selection,table;
    uint32_t count,selected[2],handles[6];
    unsigned char flags[8];
    uint32_t reserved;
} nr_parry_source_point;
typedef struct nr_parry_semantics {
    uint64_t actor_epoch,window_flags;
    uint16_t weapon_reference,guard_reference;
    int32_t base_skill;
    uint16_t weapon_type,valid;
    uint32_t already_processed;
} nr_parry_semantics;
typedef char nr_parry_semantics_is_32_bytes[(sizeof(nr_parry_semantics)==32)?1:-1];
typedef char nr_parry_source_point_is_96_bytes[(sizeof(nr_parry_source_point)==96)?1:-1];
/* Compact creation receipts reuse the existing 256-byte context payload.
 * UUIDs are resolved from creation lineage by the existing Python journal. */
typedef struct nr_parry_inventory_item {
    uint64_t creation_id,native_version;
    uint32_t handle,definition;
    int32_t custom_id,attachments[3];
} nr_parry_inventory_item;
typedef struct nr_parry_inventory {
    uint64_t creation_epoch;
    uint32_t abi,valid;
    nr_parry_inventory_item items[6];
} nr_parry_inventory;
typedef char nr_parry_inventory_is_256_bytes[(sizeof(nr_parry_inventory)==256)?1:-1];
static void parry_source_snapshot(nr_lineage_context *out,uint64_t source,uint64_t packet) {
    nr_parry_source_point p={0};uint64_t flags=0,again=0;uint32_t selection[2],handles[6];unsigned char bits[6];
    p.abi=4;p.source=source;
    if(lineage_read(&p.source_handle,source+8,8))p.readable|=1;
    if(lineage_read(&p.controller,source+0x630,8) && p.controller &&
       lineage_read(&p.selection,source+0x670,8) && p.selection &&
       lineage_read(&p.table,p.controller+0x18,8) && p.table &&
       lineage_read(&p.count,p.controller+0x20,4) && p.count>=6 && p.count<=32 &&
       lineage_read(&flags,p.controller+0x30,8) && flags &&
       lineage_read(p.selected,p.selection+4,8) && p.selected[0]<=2 && p.selected[1]<=2 &&
       lineage_read(p.handles,p.table,sizeof(p.handles)) && lineage_read(p.flags,flags,6) &&
       lineage_read(selection,p.selection+4,8) && !memcmp(selection,p.selected,8) &&
       lineage_read(handles,p.table,sizeof(handles)) && !memcmp(handles,p.handles,sizeof(handles)) &&
       lineage_read(bits,flags,6) && !memcmp(bits,p.flags,6) &&
       lineage_read(&again,source+0x630,8) && again==p.controller &&
       lineage_read(&again,source+0x670,8) && again==p.selection &&
       lineage_read(&again,p.controller+0x18,8) && again==p.table &&
       lineage_read(&again,p.controller+0x30,8) && again==flags)p.readable|=2;
    memcpy(out->player_raw,&p,sizeof(p));out->readable|=32;
    /* The packet kind/reaction remain in nr_parry_point. ABI4 uses actor_raw
     * for the event's inventory identity instead of redundant packet bytes. */
    (void)packet;
}
static void parry_items_snapshot(nr_lineage_record *v,int after,const nr_parry_point *point) {
    nr_lineage_context *context=after?&v->context_after:&v->context_before;
    nr_lineage_item *right=after?&v->item_after:&v->item_before;
    nr_lineage_item *left=after?&v->source_item_after:&v->source_item_before;
    nr_parry_source_point source;uintptr_t manager=0,again=0;uint32_t selected[2],handles[6];
    memcpy(&source,context->player_raw,sizeof(source));
    /* The item manager belongs to the local player. Never resolve a peer's
     * handles through it. The two existing item fields mean controller groups 0/1 (left/right). */
    if(!(point->readable&8) || !point->local || point->source!=point->local || !(source.readable&2))return;
    if(!lineage_read(&manager,(uintptr_t)lineage_image+expected_lineage_profile.item_manager_rva,8) || !manager)return;
    lineage_item_handle(right,manager,source.handles[source.selected[0]]);
    lineage_item_handle(left,manager,source.handles[source.selected[1]+3]);
    if(!lineage_read(&again,(uintptr_t)lineage_image+expected_lineage_profile.item_manager_rva,8) || again!=manager ||
       !lineage_read(selected,source.selection+4,sizeof(selected)) || memcmp(selected,source.selected,sizeof(selected)) ||
       !lineage_read(handles,source.table,sizeof(handles)) || memcmp(handles,source.handles,sizeof(handles))) {
        memset(right,0,sizeof(*right));memset(left,0,sizeof(*left));return;
    }
    context->item_manager=manager;context->readable|=16;
    {
        nr_parry_semantics semantic={0};nr_actor_source actor;
        uint64_t modules=0,reaction=0;uint32_t refs[2],later[2];int32_t override=0;nr_lineage_item *used;
        semantic.weapon_reference=semantic.guard_reference=UINT16_MAX;semantic.base_skill=-1;
        /* WeaponParameterReference (act154) sets actor+704; guard (act160) sets +708. Values 0/1 are
         * weapon hands; 2 is Executor's skill. The parent uses this getter
         * for the weapon's parry power before accepting the counter. */
        if(nr_provider_actor_read(&actor)==NR_APPLIED && actor.status && actor.actor==point->source &&
           lineage_read(refs,point->source+0x704,8) && refs[0]<=9 && refs[1]<=9 &&
           lineage_read(&modules,point->source+0x1b8,8) && modules &&
           lineage_read(&reaction,modules+8,8) && reaction &&
           lineage_read(&semantic.window_flags,reaction+0x58,8) &&
           lineage_read(&semantic.already_processed,point->reaction+0x260,4)) {
            semantic.weapon_reference=(uint16_t)refs[0];semantic.guard_reference=(uint16_t)refs[1];
            semantic.actor_epoch=actor.epoch;semantic.valid=1;
            if(semantic.weapon_reference<=1 && semantic.guard_reference==semantic.weapon_reference) {
                used=semantic.weapon_reference?left:right;
                memcpy(&override,used->raw+0x1c,4);
                if(used->readable==7 && nr_provider_parry_weapon(*(uint32_t*)(used->raw+12),override,
                   &semantic.base_skill,&semantic.weapon_type)==NR_APPLIED)semantic.valid|=2;
            }
            if(!lineage_read(later,point->source+0x704,8) || memcmp(later,refs,8))semantic.valid=0;
        }
        memcpy(context->player_raw+96,&semantic,sizeof(semantic));
        {
            nr_parry_inventory inventory={0};nr_marker_item items[6];uint32_t slot;
            inventory.abi=1;
            if(semantic.valid==3 && nr_creation_marker_items(point->source,source.handles,items,&inventory.creation_epoch)==NR_APPLIED &&
               lineage_read(selected,source.selection+4,sizeof(selected)) && !memcmp(selected,source.selected,sizeof(selected)) &&
               lineage_read(handles,source.table,sizeof(handles)) && !memcmp(handles,source.handles,sizeof(handles))) {
                inventory.valid=1;
                for(slot=0;slot<6;slot++) {
                    nr_parry_inventory_item *item=inventory.items+slot;
                    item->creation_id=items[slot].creation_id;item->native_version=items[slot].native_version;
                    item->handle=items[slot].handle;item->definition=items[slot].definition;
                    item->custom_id=items[slot].custom_id;memcpy(item->attachments,items[slot].attachments,12);
                }
            }
            memcpy(context->actor_raw,&inventory,sizeof(inventory));context->readable|=64;
        }
    }
}
static void parry_snapshot(nr_lineage_record *v,int after) {
    nr_parry_point p={0};uint64_t modules=0,stats=0,world=0,again=0;
    p.abi=1;p.module=v->entry.args[0];p.source=v->entry.args[1];p.packet=v->entry.args[2];
    if(lineage_read(&p.target,p.module+8,8) && p.target &&
       lineage_read(&again,p.module+8,8) && again==p.target)p.readable|=1;
    if(lineage_read(&p.packet_kind,p.packet+0x34,4))p.readable|=2;
    if((p.readable&1) && lineage_read(&modules,p.target+0x1b8,8) && modules &&
       lineage_read(&p.reaction,modules+8,8) && p.reaction &&
       lineage_read(&p.reaction_flags,p.reaction+0x30,4) && lineage_read(&p.reaction_kind,p.reaction+0x38,4) &&
       lineage_read(&again,p.target+0x1b8,8) && again==modules)p.readable|=4;
    if(lineage_read(&world,(uintptr_t)lineage_image+expected_lineage_profile.world_rva,8) && world &&
       lineage_read(&p.local,world+0x174e8,8))p.readable|=8;
    if((p.readable&1) && lineage_read(&p.target_handle,p.target+8,8))p.readable|=16;
    if(modules && lineage_read(&stats,modules,8) && stats && lineage_read(&p.target_hp,stats+0x140,4))p.readable|=32;
    memcpy(after?v->inventory_after:v->inventory_before,&p,sizeof(p));
    v->readable|=1U<<(after?4:0);
    parry_source_snapshot(after?&v->context_after:&v->context_before,p.source,p.packet);
    parry_items_snapshot(v,after,&p);
}
