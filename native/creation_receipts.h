#ifndef NR_CREATION_RECEIPTS_H
#define NR_CREATION_RECEIPTS_H
#include "lineage_capture.h"
#include "provider_sources.h"
#define NR_CREATION_PAGE 8
enum nr_creation_state { NR_CREATION_PHASE_PENDING=0,NR_CREATION_CURRENT=1,NR_CREATION_INVALID=2 };
enum nr_creation_reason { NR_CREATION_OK=0,NR_CREATION_UNADMITTED=1,NR_CREATION_CHANGED=2,NR_CREATION_SOURCE_LOST=3,NR_CREATION_CAPACITY=4 };
/* Native provenance IDs are process/epoch scoped. They are not account, scene,
 * quality or durable item IDs. Address is only an ephemeral observation. */
typedef struct nr_creation_receipt {
    uint64_t sequence,creation_id,native_version,current_version,occurred_ms,checked_ms;
    uint64_t address,actor,domain_key,domain_revision;
    uint32_t kind,handle,before_definition,definition,state,reason,mapped,reserved;
    int32_t attachments[3];uint32_t padding;
    char domain_uuid[40];
} nr_creation_receipt;
typedef struct nr_creation_packet {
    uint32_t abi,record_size,count,source_active;
    uint64_t epoch,process_started,uptime_ms,phase_calls,first_sequence,last_sequence;
    uint32_t rejected,capacity_lost,pending_claims,reserved;
    nr_creation_receipt records[NR_CREATION_PAGE];
} nr_creation_packet;
/* The only pipe write is a finite domain-key agreement. No pointer, permission,
 * session, quality, attachment/proxy or function address can be supplied. */
typedef struct nr_creation_claim {
    uint64_t epoch,process_started,creation_id,native_version,domain_key,domain_revision,expected_revision;
    char domain_uuid[40];
} nr_creation_claim;
typedef struct nr_creation_quality_record {
    uint64_t sequence,creation_id,native_version,checked_ms;
    nr_weapon_quality before,after;
} nr_creation_quality_record;
typedef struct nr_creation_sources_packet {
    nr_provider_sources source;
    uint64_t epoch,first_sequence,last_sequence,read_ms;
    uint32_t count,reserved;
    nr_creation_quality_record records[NR_CREATION_PAGE];
} nr_creation_sources_packet;
/* Internal actual hook observer. Not exported and never reachable through IPC. */
void nr_creation_begin(void *module);
void nr_creation_end(void);
void nr_creation_observe(const nr_lineage_record*);
NR_API void nr_creation_phase(uint64_t run_ms,uint32_t thread,uint32_t group);
NR_API int nr_creation_read(uint64_t after,nr_creation_packet*);
NR_API int nr_creation_agree(const nr_creation_claim*);
NR_API int nr_creation_sources_read(uint64_t after,nr_creation_sources_packet*);
typedef struct nr_creation_stream {
    uint32_t abi,item_capacity,history_capacity,active_items;
    uint64_t process_started,epoch,first_sequence,last_sequence,acknowledged,retired_through,fresh_call_id,fresh_floor;
    uint32_t capacity_lost,reserved;
} nr_creation_stream;
typedef struct nr_creation_ack {uint64_t process_started,epoch,expected_ack,consumed;} nr_creation_ack;
void nr_creation_prepare_scope(uint64_t call_id);
void nr_creation_new_run(uint64_t call_id);
NR_API int nr_creation_stream_read(nr_creation_stream*);
NR_API int nr_creation_acknowledge(const nr_creation_ack*);
typedef struct nr_current_item {
    nr_creation_receipt receipt;nr_weapon_quality quality;nr_weapon_metadata metadata;
    int32_t override_skill,spells[2];
} nr_current_item;
typedef struct nr_current_items {
    uint32_t abi,count,next_index,done;
    uint64_t process_started,epoch,read_ms;
    nr_current_item items[8];
} nr_current_items;
NR_API int nr_creation_items_read(uint32_t after_index,nr_current_items*);
/* Typed, read-only query for an already tracked current incarnation. No
 * caller-supplied address and no recipe/default-skill inference. */
typedef struct nr_creation_skill_query {
    uint64_t process_started,epoch,creation_id,native_version;
    uint32_t handle,definition;
} nr_creation_skill_query;
NR_API int nr_creation_skill_read(const nr_creation_skill_query*,int32_t *override_skill);
/* Phase-local metadata query. Pending/unfresh live incarnations stay retained;
 * absence/invalidity only retires an execution cache, never a durable item. */
int nr_creation_key_retained(uint64_t domain_key);
/* Same admitted phase only: accept our verified metadata-only replacement
 * without minting an incarnation/version or changing historical receipts. */
int nr_creation_attachment_committed(uint64_t actor,uint64_t domain_key,uint64_t revision,
    uint32_t handle,uint32_t definition,const int32_t before[3],const int32_t after[3]);
int nr_creation_rebuilt_actor_evidence(uint64_t actor);
#endif
