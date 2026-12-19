#ifndef NR_RUNTIME_FEED_H
#define NR_RUNTIME_FEED_H
#include "runtime_gate.h"
#define NR_FEED_SNAPSHOT 32768
#define NR_FEED_EVENT 4096
#define NR_FEED_PAGE 4
typedef struct nr_runtime_event {uint64_t sequence;uint32_t size,reserved;char json[NR_FEED_EVENT];} nr_runtime_event;
typedef struct nr_runtime_packet {
    uint32_t abi,origin,state,proofs; /* origin 1=game, 2=synthetic/replay */
    uint64_t epoch,first_sequence,last_sequence,overwritten,uptime_ms,snapshot_at_ms;
    uint32_t snapshot_size,count;
    char snapshot[NR_FEED_SNAPSHOT];nr_runtime_event events[NR_FEED_PAGE];
} nr_runtime_packet;
/* In-process verified providers only. No RPC starts or publishes this feed.
 * JSON contains actual semantic receipts/current bindings, not raw-hook guesses.
 * Actor/item wire keys must already match the admitted host and A journal. */
NR_API int nr_runtime_start(uint32_t origin,uint32_t proofs);
NR_API int nr_runtime_snapshot(const char *json,uint32_t size,uint32_t proofs);
NR_API int nr_runtime_event_publish(const char *json,uint32_t size,uint32_t proofs);
NR_API int nr_runtime_read(uint64_t after,nr_runtime_packet*);
NR_API int nr_runtime_request_stop(void);
NR_API int nr_runtime_on_phase(void);
#endif
