#ifndef NR_LINEAGE_CAPTURE_H
#define NR_LINEAGE_CAPTURE_H
#include "native_hook.h"
#define NR_LINEAGE_MAGIC 0x4e524c47
#define NR_LINEAGE_KINDS 5
/* Five fixed sites only: inventory add, allocate, copy, restore, definition
 * setter. A profile is compared against the compiled allowlist, not an RPC. */
typedef struct nr_lineage_site {
    uint32_t kind,entry_rva,entry_size,entry_rsp_bias,return_rva,return_size,return_stack_delta,mode;
    unsigned char entry_prefix[32],return_prefix[32];
} nr_lineage_site;
typedef struct nr_lineage_profile {
    uint32_t magic,abi,image_size,pe_timestamp,count,item_manager_rva,game_data_rva,world_rva;
    nr_lineage_site sites[NR_LINEAGE_KINDS];
} nr_lineage_profile;
typedef struct nr_lifecycle_profile {
    uint32_t magic,abi,image_size,pe_timestamp,count,item_manager_rva,game_data_rva,world_rva;
    nr_lineage_site sites[7];
} nr_lifecycle_profile;
typedef struct nr_effect_profile {
    uint32_t magic,abi,image_size,pe_timestamp,count,item_manager_rva,game_data_rva,world_rva;
    nr_lineage_site sites[11];
} nr_effect_profile;
typedef struct nr_marker_capture_profile {
    uint32_t magic,abi,image_size,pe_timestamp,count,item_manager_rva,game_data_rva,world_rva;
    nr_lineage_site sites[12];
} nr_marker_capture_profile;
typedef struct nr_transfer_capture_profile {
    uint32_t magic,abi,image_size,pe_timestamp,count,item_manager_rva,game_data_rva,world_rva;
    nr_lineage_site sites[18];
} nr_transfer_capture_profile;
typedef struct nr_growth_rescue_capture_profile {
    uint32_t magic,abi,image_size,pe_timestamp,count,item_manager_rva,game_data_rva,world_rva;
    nr_lineage_site sites[19];
} nr_growth_rescue_capture_profile;

typedef struct nr_full_capture_profile {
    uint32_t magic,abi,image_size,pe_timestamp,count,item_manager_rva,game_data_rva,world_rva;
    nr_lineage_site sites[20];
} nr_full_capture_profile;

typedef struct nr_rescue_capture_profile {
    uint32_t magic,abi,image_size,pe_timestamp,count,item_manager_rva,game_data_rva,world_rva;
    nr_lineage_site sites[1];
} nr_rescue_capture_profile;

typedef struct nr_parry_capture_profile {
    uint32_t magic,abi,image_size,pe_timestamp,count,item_manager_rva,game_data_rva,world_rva;
    nr_lineage_site sites[1];
} nr_parry_capture_profile;
typedef struct nr_lineage_context {
    uint64_t game_data,player_data,local_inventory,world,actor,item_manager;
    uint32_t readable,reserved;
    unsigned char player_raw[128],actor_raw[256];
} nr_lineage_context;
typedef struct nr_lineage_item {
    uint64_t address;uint32_t readable,reserved;unsigned char raw[0x108];
} nr_lineage_item;
typedef struct nr_lineage_record {
    uint64_t sequence,call_id,parent_id,return_ms,return_value,entry_rsp;
    nr_raw_invocation entry;
    uint32_t state,readable,depth,reason,input_before,input_after,source_before,source_after;
    uint32_t status_before,status_after,reserved[2];
    nr_lineage_context context_before,context_after;
    nr_lineage_item item_before,item_after,source_item_before,source_item_after;
    unsigned char inventory_before[80],inventory_after[80],returned_entry[20];
    uint32_t returned_entry_readable;
    uint64_t returned_entry_address;
} nr_lineage_record;
typedef struct nr_lineage_page_info {
    uint32_t abi,record_size,count,installed,tracking,lineage_mode;
    uint64_t first_sequence,last_sequence;
} nr_lineage_page_info;
/* Default-off installation is selected by a local staged profile, never IPC.
 * Existing capture stop/drain/status applies to the complete installed group. */
NR_API int nr_hook_lineage_start(void *module,const nr_lineage_profile*);
NR_API int nr_hook_lifecycle_start(void *module,const nr_lifecycle_profile*);
NR_API int nr_hook_effects_start(void *module,const nr_effect_profile*);
NR_API int nr_hook_marker_start(void *module,const nr_marker_capture_profile*);
NR_API int nr_hook_transfer_start(void *module,const nr_transfer_capture_profile*);
NR_API int nr_hook_growth_rescue_start(void *module,const nr_growth_rescue_capture_profile*);
NR_API int nr_hook_full_start(void *module,const nr_full_capture_profile*);
/* Separate observation-only group; cannot be mixed into a running host. */
NR_API int nr_hook_parry_start(void *module,const nr_parry_capture_profile*);
NR_API int nr_hook_rescue_start(void *module,const nr_rescue_capture_profile*);
/* Check this host's installed redirects and retained trampoline image. This
 * is code integrity only, never actor/exclusion or mutation admission. */
NR_API int nr_hook_effects_valid(void *module);
int nr_attack_leaf_valid(void *module);
NR_API uint32_t nr_hook_lineage_results(nr_lineage_record*,uint32_t capacity,uint64_t after,nr_lineage_page_info*);
#endif
