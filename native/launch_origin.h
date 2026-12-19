#ifndef NR_LAUNCH_ORIGIN_H
#define NR_LAUNCH_ORIGIN_H
#include "runtime_gate.h"
#define NR_ORIGIN_PATH 1024
#define NR_ORIGIN_CONFIG 16384
typedef struct nr_launch_origin {
    uint32_t abi,status,reason,config_size;
    uint64_t process_started,observed_ms,caller_rva;
    wchar_t self_module[NR_ORIGIN_PATH],host_module[NR_ORIGIN_PATH],config_path[NR_ORIGIN_PATH],appdata[NR_ORIGIN_PATH];
    unsigned char config[NR_ORIGIN_CONFIG];
} nr_launch_origin;
void nr_origin_module(void *module);
NR_API int nr_origin_read(nr_launch_origin*);
typedef struct nr_redirector_origin {
    uint32_t abi,status,reason,reserved;
    uint64_t process_started,observed_ms;
    wchar_t module[NR_ORIGIN_PATH];
} nr_redirector_origin;
/* Observes a loaded Redirector and its explicit ME3-owned save configuration. */
NR_API int nr_redirector_read(nr_redirector_origin*);
#endif
