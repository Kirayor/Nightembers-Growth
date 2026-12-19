#ifndef NR_RUNE_BALANCE_H
#define NR_RUNE_BALANCE_H
#include "native_calls.h"
/* Phase-only reader. RPC7 consumes properties' published snapshot, never this graph. */
int nr_rune_balance_capture(void*,const nr_actor_binding*,uint32_t*);
/* Internal game-thread receipt read; never invoked by an IPC reader. */
int nr_rune_balance_at_event(void*,const nr_actor_binding*,uint32_t*);
int nr_rune_balance_debit(void*,const nr_actor_binding*,int32_t,int32_t,int32_t*);
#endif
