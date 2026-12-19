#ifndef NR_SOURCE_WITNESS_H
#define NR_SOURCE_WITNESS_H
#include <windows.h>
#include <stdint.h>
#include <string.h>
typedef uint32_t (WINAPI *nr_original_match_fn)(uint64_t,uint32_t,const unsigned char*,uint32_t);
static int nr_source_matches(void *image,uint32_t rva,const unsigned char *expected,uint32_t size) {
 HMODULE owner;nr_original_match_fn match;uint32_t offset;
 if(!image || !expected || !size || size>128)return 0;
 __try {
  if(!memcmp((unsigned char*)image+rva,expected,size))return 1;
  owner=GetModuleHandleW(L"NightembersRewards.dll");if(!owner)return 0;
  match=(nr_original_match_fn)GetProcAddress(owner,"NightembersOriginalBytesMatch");
  if(!match)return 0;
  for(offset=0;offset<size;offset+=64){uint32_t count=size-offset;if(count>64)count=64;
   if(match((uint64_t)(uintptr_t)image,rva+offset,expected+offset,count)!=1)return 0;
  }
  return 1;
 } __except(EXCEPTION_EXECUTE_HANDLER){return 0;}
}
#endif
