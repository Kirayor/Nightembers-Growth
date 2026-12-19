/* Substitute only the native table lookup in the three-slot weapon generation loop. */
#include <intrin.h>
#include <stdint.h>
#include <string.h>
extern void nr_role_pair_thunk(void);
void *nr_role_native_lookup;

static int install_role_pair_lookup(unsigned char *image) {
    static const unsigned char original[16]={0x48,0x8d,0x4c,0x24,0x40,0xe8,0x86,0x9d,0xff,0xff,0x48,0x8d,0x4c,0x24,0x40,0xe8};
    static const unsigned char first_result[]={0x42,0x89,0x44,0x25,0xc7};
    unsigned char *site=image+0xe74d10,*relay=NULL;
    uintptr_t start=(uintptr_t)site & ~(uintptr_t)0xffff, address;
    DWORD protection;int32_t displacement;
    __declspec(align(16)) LONG64 expected[2], replacement[2];
    void (*destination)(void)=nr_role_pair_thunk;
    if(memcmp(site,original,sizeof(original)) || memcmp(image+0xe74d50,first_result,sizeof(first_result)))return 0;
    for(address=start+0x10000;address-start<0x70000000;address+=0x10000) {
        MEMORY_BASIC_INFORMATION info;
        if(!VirtualQuery((void*)address,&info,sizeof(info)))break;
        if(info.State==MEM_FREE) {
            relay=VirtualAlloc((void*)address,4096,MEM_COMMIT|MEM_RESERVE,PAGE_READWRITE);
            if(relay)break;
        }
        if(info.RegionSize>=0x10000) {
            uintptr_t end=(uintptr_t)info.BaseAddress+info.RegionSize;
            if(end>address+0x10000)address=((end-1)&~(uintptr_t)0xffff);
        }
    }
    if(!relay)return 0;
    memcpy(relay,"\xff\x25\x00\x00\x00\x00",6);
    memcpy(relay+6,&destination,sizeof(destination));
    if(!VirtualProtect(relay,4096,PAGE_EXECUTE_READ,&protection))goto failed;
    FlushInstructionCache(GetCurrentProcess(),relay,14);
    memcpy(expected,original,16);memcpy(replacement,original,16);
    displacement=(int32_t)((intptr_t)relay-(intptr_t)(site+10));
    memcpy((unsigned char*)replacement+6,&displacement,4);
    nr_role_native_lookup=image+0xe6eaa0;
    if(!VirtualProtect(site,16,PAGE_EXECUTE_READWRITE,&protection))goto failed;
    {
        int installed=_InterlockedCompareExchange128((volatile LONG64*)site,replacement[1],replacement[0],expected);
        DWORD ignored;
        VirtualProtect(site,16,protection,&ignored);
        if(!installed)goto failed;
    }
    FlushInstructionCache(GetCurrentProcess(),site,16);
    return 1;
failed:
    VirtualFree(relay,0,MEM_RELEASE);
    return 0;
}
