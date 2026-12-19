#ifndef NR_NATIVE_IPC_H
#define NR_NATIVE_IPC_H
#include "runtime_gate.h"
#define NR_RPC_MAGIC 0x4e525043
#define NR_RPC_MAX (1024*1024)
enum nr_rpc_command { NR_RPC_INFO=1, NR_RPC_SUBMIT=2, NR_RPC_POLL=3, NR_RPC_PROBE=4,NR_RPC_FENCE=5,NR_RPC_BOOTSTRAP=6,NR_RPC_PROPERTIES=7,NR_RPC_CANCEL=8,NR_RPC_INVOCATIONS=9,NR_RPC_RESULTS=10,NR_RPC_CAPTURE_STOP=11,NR_RPC_CAPTURE_STATUS=12,NR_RPC_RUNTIME=13,NR_RPC_RUNTIME_STOP=14,NR_RPC_INVENTORY_EVIDENCE=15,NR_RPC_LINEAGE_RESULTS=16,NR_RPC_CREATION_RECEIPTS=17,NR_RPC_CREATION_AGREE=18 };
typedef struct nr_rpc_header { uint32_t magic,abi,command,size;uint64_t request; } nr_rpc_header;
/* RPC is local to the current Windows account. Registration and hook arming
 * are deliberately not network commands; only the in-process verified host
 * may establish native ownership and enable invocation. */
NR_API int nr_ipc_start(const wchar_t *pipe_name);
NR_API int nr_ipc_start_observer(const wchar_t *pipe_name);
NR_API int nr_ipc_stop(void);
NR_API uint32_t nr_ipc_last_error(void);
#endif
