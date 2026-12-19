#ifndef NR_SHARED_REWARD_HOOKS_H
#define NR_SHARED_REWARD_HOOKS_H
#include <windows.h>
#include <stdint.h>
#include <string.h>
typedef struct nr_shared_info {
 uint32_t abi,rva;uint64_t image,original,current;uint32_t stolen,code_size;
 unsigned char before[32],patch[32];
} nr_shared_info;
typedef uint32_t (WINAPI *nr_shared_query_fn)(uint32_t,nr_shared_info*);
typedef uint32_t (WINAPI *nr_shared_swap_fn)(uint32_t,uint64_t,uint64_t);
typedef struct nr_shared_link {nr_shared_info info;void *observer;} nr_shared_link;
static nr_shared_link shared_links[7];
static uint32_t shared_count;
static nr_shared_query_fn shared_query;
static nr_shared_swap_fn shared_swap;
static int shared_rva(uint32_t rva) {return rva==0x570410 || rva==0x5759e0 || rva==0x57ca60 || rva==0x57b490 || rva==0x3c80a0 || rva==0x7e91a0 || rva==0x6c16f0;}
/* 0: native unshared entry, 1: verified owner, -1: refuse a mismatched owner. */
static int shared_prepare(void *base,uint32_t rva,const unsigned char *prefix,uint32_t size) {
 HMODULE module,pin;nr_shared_info info={0};nr_shared_link *link;
 if(!shared_rva(rva))return 0;
 module=GetModuleHandleW(L"NightembersRewards.dll");if(!module)return 0;
 shared_query=(nr_shared_query_fn)GetProcAddress(module,"NightembersSharedHookQuery");
 shared_swap=(nr_shared_swap_fn)GetProcAddress(module,"NightembersSharedHookSwap");
 if(!shared_query || !shared_swap || shared_count>=7 || size>32)return -1;
 if(!shared_query(rva,&info))return memcmp((unsigned char*)base+rva,prefix,size)?-1:0;
 if(info.abi!=1 || info.rva!=rva || info.image!=(uint64_t)(uintptr_t)base || !info.original || info.current!=info.original ||
    !info.stolen || info.stolen>32 || !info.code_size || info.code_size>256 || memcmp(info.before,prefix,size) ||
    memcmp((unsigned char*)base+rva,info.patch,info.stolen))return -1;
 if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_PIN,(LPCWSTR)(uintptr_t)shared_query,&pin))return -1;
 link=&shared_links[shared_count++];memset(link,0,sizeof(*link));link->info=info;return 1;
}
static nr_shared_link *shared_find(uint32_t rva) {
 uint32_t i;for(i=0;i<shared_count;i++)if(shared_links[i].info.rva==rva)return &shared_links[i];return NULL;
}
static int shared_bad_ip(uintptr_t ip) {
 uint32_t i;for(i=0;i<shared_count;i++)if(ip>=shared_links[i].info.original && ip<shared_links[i].info.original+shared_links[i].info.code_size)return 1;
 return 0;
}
/* Called inside the existing process quiet window. Exported operations use no
 * locks or allocations, so suspended peer threads cannot hold a needed lock. */
static int shared_valid(int adding) {
 uint32_t i;for(i=0;i<shared_count;i++) {
  nr_shared_link *link=&shared_links[i];nr_shared_info live={0};
  uint64_t expected=adding?link->info.original:(uint64_t)(uintptr_t)link->observer;
  if(!link->observer || !shared_query(link->info.rva,&live) || live.current!=expected || live.original!=link->info.original ||
     live.image!=link->info.image || memcmp((void*)(uintptr_t)(live.image+live.rva),link->info.patch,link->info.stolen))return 0;
 }return 1;
}
static int shared_switch(int adding) {
 uint32_t i;
 for(i=0;i<shared_count;i++) {
  nr_shared_link *link=&shared_links[i];uint64_t observer=(uint64_t)(uintptr_t)link->observer;
  if(!shared_swap(link->info.rva,adding?link->info.original:observer,adding?observer:link->info.original)) {
   int rollback=1;
   while(i){link=&shared_links[--i];observer=(uint64_t)(uintptr_t)link->observer;
    if(!shared_swap(link->info.rva,adding?observer:link->info.original,adding?link->info.original:observer))rollback=0;}
   return rollback?0:-1;
  }
 }return 1;
}
#endif
