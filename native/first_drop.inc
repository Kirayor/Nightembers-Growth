#include "lineage_capture.h"
#include <bcrypt.h>
#pragma comment(lib,"bcrypt.lib")
#include "first_drop_data.inc"
#include <stdio.h>
/* Read once before the assistant starts. A single draw applies to every
 * alias family. Only the test quality menu differs on the 947 profile. */
static volatile LONG first_percent=FIRST_CHANCE;
static int first_configure(const wchar_t *root) {
    wchar_t path[32768],s[16];
    DWORD count,i;
    int percent=0;
    if(swprintf_s(path,32768,L"%ls\\Growth.ini",root)<0)return -1;
    count=GetPrivateProfileStringW(L"Growth",L"DropPercent",L"",s,16,path);
    if(!count || count>3)return -1;
    for(i=0;i<count;i++){
        if(s[i]<L'0' || s[i]>L'9')return -1;
        percent=percent*10+(int)(s[i]-L'0');
    }
    if(percent>100)return -1;
    InterlockedExchange(&first_percent,(LONG)percent);
    return percent;
}


static int first_random(int limit) {
    ULONG n, range=(ULONG)limit, cutoff=(0u-range)%range;
    do {
        if(BCryptGenRandom(NULL,(PUCHAR)&n,sizeof(n),BCRYPT_USE_SYSTEM_PREFERRED_RNG)<0)return -1;
    } while(n<cutoff);
    return (int)(n%range);
}
static int first_choose(int group,int (*random_pick)(int)) {
    int i, n=random_pick(first_groups[group].total);
    if(n<0)return -1;
    for(i=0;i<first_groups[group].count;i++){
        int j=first_groups[group].start+i;
        if(n<first_choices[j].weight)return first_choices[j].value;
        n-=first_choices[j].weight;
    }
    return -1;
}
/* Only a matching vanilla item can relinquish its temporary recipe.
 * The same validation guards both first draws and outgoing transfers. */
static int first_alias_index(int id) {
    int forced,mixed;
    unsigned int index;
    forced=(unsigned int)id-94700000u < sizeof(first_recipes)/sizeof(first_recipes[0]);
    /* 945 shares the formal quality menu. */
    mixed=(unsigned int)id-94500000u < sizeof(first_recipes)/sizeof(first_recipes[0]);
    index=(unsigned int)id-(forced?94700000u:mixed?94500000u:94600000u);
    return index<_countof(first_recipes)?(int)index:-1;
}
static int first_pending_recipe(const unsigned char *d) {
    int id,index;
    unsigned int definition;
    size_t i;
    memcpy(&id,d+0x34,4);
    index=first_alias_index(id);
    if(index<0)return -1;
    /* The temporary recipe and its weapon (including affinity variants)
     * prove eligibility. The descriptor kind is only a diagnostic label. */
    memcpy(&definition,d+8,4);
    if(definition/100u!=(unsigned int)first_recipes[index].weapon/100u){
        unsigned int base=(definition/100u)*100u;
        size_t lo=0,hi=sizeof(first_affinities)/sizeof(first_affinities[0]);
        while(lo<hi){
            size_t mid=lo+(hi-lo)/2;
            if(first_affinities[mid].weapon<base)lo=mid+1;
            else hi=mid;
        }
        if(lo==sizeof(first_affinities)/sizeof(first_affinities[0]) ||
           first_affinities[lo].weapon!=base ||
           first_affinities[lo].origin!=(unsigned int)first_recipes[index].weapon)return -1;
    }
    /* A transfer can retain its source recipe even after smithing. Preserve the
     * entire serialized item, including the recipe used to match the pickup. */
    {
        int positive;
        memcpy(&positive,d+0x10,4);
        for(i=0;i<sizeof(growth_positives)/sizeof(growth_positives[0]);i++)
            if(growth_positives[i]==positive)return -1;
    }
    return (int)index;
}
static int first_resolve(unsigned char *d,int (*random_pick)(int)) {
    int index=first_pending_recipe(d);
    int result=1,id,skill,roll,menu,option,attachments[3]={-1,-1,-1};
    size_t i;
    if(index<0)return 0;
    memcpy(&id,d+0x34,4);
    memcpy(&skill,d+12,4);
    if(skill<0)skill=first_recipes[index].skill;
    menu=first_recipes[index].normal;
    for(i=0;i<sizeof(first_parries)/sizeof(first_parries[0]);i++)
        if(first_parries[i]==skill){menu=first_recipes[index].parry;break;}
    roll=random_pick(100);
    if(roll<0)return 0;
    if(roll<first_percent){
        option=first_choose(id>=94700000?first_forced_groups[menu]:menu,random_pick);
        if(option<0)goto consume;
        for(i=0;i<3 && first_slots[option].pools[i]>=0;i++){
            int pool = first_slots[option].pools[i];
            attachments[i]=first_choose(pool,random_pick);
            if(attachments[i]<0)goto consume;
        }
        memcpy(d+0x10,attachments,sizeof(attachments));
        result=2;
    }
consume:
    memcpy(d+0x34,&first_recipes[index].original,4);
    return result;
}
static int first_keep_slots(unsigned char *d) {
    int index=first_pending_recipe(d);
    if(index<0)return 0;
    memcpy(d+0x34,&first_recipes[index].original,4);
    return 3;
}
/* A native inventory item may still hold its lottery alias. Both a manual
 * drop (23) and replacement during pickup (27) serialize owned equipment.
 * Do this before rolling, independent of Growth identity or transfer readiness.
 * Only live ancestors on this thread are passed in, after stack unwinding. */
static int first_place(unsigned char *d,int (*draw)(int),const nr_lineage_record *parents,uint32_t depth) {
    while(depth) {
        uint32_t kind=parents[--depth].entry.kind;
        if(kind==23 || kind==27) {
            /* A skipped draw must not survive into the next owner's
             * inventory. Finalize just this descriptor, never its twins. */
            return first_keep_slots(d);
        }
    }
    return first_resolve(d,draw);
}

/* Direct awards can bypass world placement. Only consume a still-live
 * recipe on a validated local weapon. Never reconstruct it from its type. */
static int first_materialized(unsigned char *item,const unsigned char *snapshot,int (*pick)(int)) {
    unsigned char d[96]={0};
    int result;
    if(memcmp(item,snapshot,0x48))return 0;
    memcpy(d+8,snapshot+12,4);
    memcpy(d+12,snapshot+0x1c,16);
    memcpy(d+0x34,snapshot+0x44,4);
    result=first_resolve(d,pick);
    if(!result || memcmp(item,snapshot,0x48))return 0;
    if(result==2)memcpy(item+0x20,d+0x10,12);
    memcpy(item+0x44,d+0x34,4);
    if(memcmp(item+0x44,d+0x34,4) || memcmp(item+0x20,d+0x10,12))return 0;
    return result;
}

