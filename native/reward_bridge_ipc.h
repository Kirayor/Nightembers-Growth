#ifndef NR_REWARD_BRIDGE_IPC_H
#define NR_REWARD_BRIDGE_IPC_H
/* Forward only to an already loaded standalone runtime. No engine calls here. */
#include <stdint.h>
#include <windows.h>
typedef struct nr_reward_request {
 uint32_t abi,kind;uint64_t scope,ticket,ball;
 uint32_t revision,slot,goods[3],tiers[3],refresh_mask,map;
 float position[3];uint32_t reserved;
} nr_reward_request;
typedef struct nr_reward_reply {
 uint32_t abi,status;uint64_t ticket,ball;uint32_t revision,handles[3];
} nr_reward_reply;
typedef struct nr_reward_event {
 uint64_t sequence,scope,ball;uint32_t kind,slot,revision,good;int32_t level;uint32_t reserved;
} nr_reward_event;
typedef struct nr_reward_eligibility {
 uint32_t abi,count;uint64_t scope,sampled_ms;int32_t owners[64];
} nr_reward_eligibility;
static uint32_t reward_bridge_eligibility(uint64_t scope,nr_reward_eligibility *out) {
 HMODULE module=GetModuleHandleW(L"NightembersRewards.dll");
 typedef uint32_t (WINAPI *read_fn)(uint64_t,nr_reward_eligibility*);
 read_fn read=module?(read_fn)GetProcAddress(module,"NightembersRewardEligibility"):NULL;
 return read?read(scope,out):3;
}
static uint32_t reward_bridge_submit(const nr_reward_request *request) {
 HMODULE module=GetModuleHandleW(L"NightembersRewards.dll");
 typedef uint32_t (WINAPI *submit_fn)(const nr_reward_request*);
 submit_fn submit=module?(submit_fn)GetProcAddress(module,"NightembersRewardSubmit"):NULL;
 return submit?submit(request):3;
}
static uint32_t reward_bridge_poll(uint64_t scope,uint64_t ticket,nr_reward_reply *reply) {
 HMODULE module=GetModuleHandleW(L"NightembersRewards.dll");
 typedef uint32_t (WINAPI *poll_fn)(uint64_t,uint64_t,nr_reward_reply*);
 poll_fn poll=module?(poll_fn)GetProcAddress(module,"NightembersRewardPoll"):NULL;
 return poll?poll(scope,ticket,reply):3;
}
static uint32_t reward_bridge_event(uint64_t scope,uint64_t after,nr_reward_event *event) {
 HMODULE module=GetModuleHandleW(L"NightembersRewards.dll");
 typedef uint32_t (WINAPI *event_fn)(uint64_t,uint64_t,nr_reward_event*);
 event_fn next=module?(event_fn)GetProcAddress(module,"NightembersRewardEvent"):NULL;
 return next?next(scope,after,event):3;
}
#endif
