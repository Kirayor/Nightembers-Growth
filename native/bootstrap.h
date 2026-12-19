#ifndef NR_BOOTSTRAP_H
#define NR_BOOTSTRAP_H
#include "native_calls.h"
#include "scheduler.h"
#define NR_BOOTSTRAP_MAGIC 0x4e524253
#define NR_CONTINUOUS_EVENTS UINT32_MAX
typedef struct nr_bootstrap_config {uint32_t magic,abi,phase_probe,capture_seconds;nr_route_profile route;nr_scheduler_profile scheduler;} nr_bootstrap_config;
typedef struct nr_bootstrap_observation {uint32_t state,error;uint64_t process_started;nr_scheduler_observation scheduler;} nr_bootstrap_observation;
NR_API int nr_bootstrap_read(nr_bootstrap_observation*);
NR_API int nr_bootstrap_stop(void);
#endif
