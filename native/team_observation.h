#ifndef NR_TEAM_OBSERVATION_H
#define NR_TEAM_OBSERVATION_H
#include "runtime_gate.h"
#define NR_TEAM_OBSERVATION_CAPACITY 64
typedef struct nr_team_member_observation {
    uint64_t key;
    int32_t player_index,record_id;
    unsigned char flags[6],padding[2];
} nr_team_member_observation;
typedef struct nr_team_observation {
    uint32_t abi,available,readable,reason,count,semantic_ready;
    uint64_t process_started,read_ms,steam_id,network,identity,online,online_inner;
    uint64_t begin,end,local_key,session_id;
    nr_team_member_observation members[NR_TEAM_OBSERVATION_CAPACITY];
} nr_team_observation;
/* Fixed-image reads only. Keys are not asserted to be Steam IDs and a native
 * session identifier is not promoted to the mod's durable expedition UUID. */
NR_API void nr_team_observation_begin(void *image);
NR_API int nr_team_observation_read(nr_team_observation *out);
/* Only this mod's rescue-state member key may be read or written. */
typedef struct nr_rescue_exchange {
    uint64_t lobby;
    uint32_t server_time,count;
    uint64_t accounts[3];
    char values[3][384];
} nr_rescue_exchange;
void nr_rescue_lobby(uint64_t expected_lobby,uint64_t game_session,const char *value,nr_rescue_exchange *out);
#endif
