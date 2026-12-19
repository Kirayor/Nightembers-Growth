#define NR_BUILD
#include "lifecycle_source.h"
#include "provider_sources.h"
#include "launch_origin.h"
#include "creation_receipts.h"
#include <windows.h>
#include <string.h>
#include <stdio.h>
static SRWLOCK life_lock=SRWLOCK_INIT;
static nr_lifecycle_event events[64];
static unsigned char *image;
static uint64_t epoch,started,sequence;
static uint64_t boundary_generation;
static uint32_t enabled,lost;
/* Atomic owned sidecar snapshots: entry is flushed as pending BEFORE the
 * original routine; completed events are flushed BEFORE becoming observable.
 * This closes the Python-poll crash window without writing the game save. */
typedef struct lifecycle_journal {
    uint32_t magic,abi,size,pending;
    uint64_t process_started,epoch,last_sequence,steam_id,read_ms;
    uint32_t source_lost,count;
    nr_launch_origin origin;
    nr_lifecycle_event events[64];
    nr_redirector_origin redirector;
} lifecycle_journal;
static lifecycle_journal disk;
static wchar_t journal_dir[NR_ORIGIN_PATH],journal_path[NR_ORIGIN_PATH],journal_temp[NR_ORIGIN_PATH];
static uint32_t journal_ready,pending;
static int directory(const wchar_t *path){return CreateDirectoryW(path,NULL) || GetLastError()==ERROR_ALREADY_EXISTS;}
static int journal_open(void) {
    wchar_t *end;
    if(journal_ready)return 1;
    (void)nr_origin_read(&disk.origin);
    (void)nr_redirector_read(&disk.redirector);
    if(disk.origin.status!=1 || disk.origin.process_started!=started || !nr_provider_account_now())return 0;
    if(!directory(disk.origin.appdata) || _snwprintf_s(journal_dir,NR_ORIGIN_PATH,_TRUNCATE,L"%s\\Nightembers",disk.origin.appdata)<0 || !directory(journal_dir))return 0;
    end=journal_dir+wcslen(journal_dir);
    if((size_t)(end-journal_dir)+14>=NR_ORIGIN_PATH)return 0;
    wcscpy_s(end,NR_ORIGIN_PATH-(size_t)(end-journal_dir),L"\\lifecycle-v1");if(!directory(journal_dir))return 0;
    if(_snwprintf_s(journal_path,NR_ORIGIN_PATH,_TRUNCATE,L"%s\\%llu-%llu.bin",journal_dir,(unsigned long long)started,(unsigned long long)epoch)<0 ||
       _snwprintf_s(journal_temp,NR_ORIGIN_PATH,_TRUNCATE,L"%s.tmp",journal_path)<0)return 0;
    journal_ready=1;return 1;
}
static int journal_save(void) {
    HANDLE file;DWORD written=0,error;uint64_t first,i,deadline;int ok;
    if(!journal_open())return 0;
    disk.magic=0x4e524a4c;disk.abi=2;disk.size=sizeof(disk);disk.pending=pending;
    disk.process_started=started;disk.epoch=epoch;disk.last_sequence=sequence;disk.steam_id=nr_provider_account_now();disk.read_ms=GetTickCount64();
    disk.source_lost=lost;disk.count=(uint32_t)(sequence>64?64:sequence);first=sequence-disk.count+1;
    memset(disk.events,0,sizeof(disk.events));for(i=0;i<disk.count;i++)disk.events[i]=events[(first+i-1)%64];
    file=CreateFileW(journal_temp,GENERIC_WRITE,FILE_SHARE_READ,NULL,CREATE_ALWAYS,FILE_ATTRIBUTE_NORMAL,NULL);
    if(file==INVALID_HANDLE_VALUE)return 0;
    ok=WriteFile(file,&disk,sizeof(disk),&written,NULL) && written==sizeof(disk) && FlushFileBuffers(file);CloseHandle(file);
    if(!ok)return 0;
    /* A short-lived reader may overlap replacement on Windows. Retry only
     * these sharing/access failures for a bounded window; a surviving .tmp
     * remains failure evidence and must never be treated as committed. */
    deadline=GetTickCount64()+50;
    do {
        if(MoveFileExW(journal_temp,journal_path,MOVEFILE_REPLACE_EXISTING|MOVEFILE_WRITE_THROUGH))return 1;
        error=GetLastError();
        if((error!=ERROR_ACCESS_DENIED && error!=ERROR_SHARING_VIOLATION) || GetTickCount64()>=deadline)return 0;
        Sleep(1);
    } while(1);
}
void nr_lifecycle_begin(void *module,int active) {
    nr_provider_sources source;(void)nr_provider_sources_read(&source);
    AcquireSRWLockExclusive(&life_lock);image=module;enabled=(uint32_t)active;epoch++;started=source.process_started;
    sequence=lost=pending=journal_ready=0;boundary_generation=0;memset(events,0,sizeof(events));ReleaseSRWLockExclusive(&life_lock);
}
void nr_lifecycle_stop(void){AcquireSRWLockExclusive(&life_lock);if(enabled && journal_ready){lost=1;(void)journal_save();}enabled=0;ReleaseSRWLockExclusive(&life_lock);}
void nr_lifecycle_enter(uint64_t call_id,uint32_t kind) {
    AcquireSRWLockExclusive(&life_lock);
    if(enabled){if(kind==16)nr_creation_prepare_scope(call_id);pending++;if(!journal_save())lost=1;}
    ReleaseSRWLockExclusive(&life_lock);
}
void nr_lifecycle_observe(const nr_lineage_record *r) {
    nr_lifecycle_event out={0};uint64_t account;
    if(r->entry.kind<16)return;
    account=nr_provider_account_now();
    AcquireSRWLockExclusive(&life_lock);if(!enabled)goto done;
    out.call_id=r->call_id;out.entry_ms=r->entry.monotonic_ms;out.observed_ms=r->return_ms;
    out.steam_id=account;out.actor=r->context_after.actor;out.source_kind=r->entry.kind;out.state=r->state;
    if(r->state!=NR_CALL_RETURNED || (r->readable&0x11)!=0x11 || !r->context_before.game_data ||
       r->context_before.game_data!=r->context_after.game_data) {out.reason=1;lost=1;goto emit;}
    out.mode_before=r->inventory_before[8];out.mode_after=r->inventory_after[8];
    out.phase_before=r->inventory_before[14];out.phase_after=r->inventory_after[14];
    if(r->entry.kind==16) {
        /* C27870 changes mode only in the actual accepted move/reset branch.
         * Same-mode map loads never become fresh starts. */
        if(out.mode_before<=3 && out.mode_before!=2 && out.mode_after==2)out.kind=1;
        else if(out.mode_before==2 && out.mode_after==0)out.kind=3;
    } else if(r->entry.kind==17 && r->entry.stack_readable &&
              r->entry.stack[0]==(uint64_t)(uintptr_t)image+0x6b255d && (r->return_value&255)==1 && out.mode_after==2) {
        /* Python recovers flushed prior-source boundaries before selecting
         * the registered run. A local active row alone is insufficient. */
        out.kind=2;
    }
emit:if(out.kind==1 || out.kind==3)boundary_generation++;
    if(out.kind==1)nr_creation_new_run(out.call_id);
    out.sequence=++sequence;events[(sequence-1)%64]=out;
    if(pending)pending--;else lost=1;
    if(!journal_save())lost=1;
done:ReleaseSRWLockExclusive(&life_lock);
}
uint64_t nr_lifecycle_boundary_generation(void) {
    uint64_t value;AcquireSRWLockShared(&life_lock);value=boundary_generation;ReleaseSRWLockShared(&life_lock);return value;
}
NR_API int nr_lifecycle_read(uint64_t after,nr_lifecycle_packet *out) {
    uint64_t first,i,root=0,again=0;unsigned char before[16],later[16];nr_capture_status status;
    if(!out)return NR_UNSUPPORTED;memset(out,0,sizeof(*out));(void)nr_hook_capture_status(&status);
    out->steam_id=nr_provider_account_now();
    AcquireSRWLockShared(&life_lock);out->abi=1;out->source_enabled=enabled;out->tracking=(uint32_t)(enabled && status.installed && status.tracking);
    out->epoch=epoch;out->process_started=started;out->source_lost=lost;out->read_ms=GetTickCount64();
    first=sequence>64?sequence-63:1;out->first_sequence=first;out->last_sequence=sequence;
    if(image) {
        __try {
            memcpy(&root,image+0x3c078d0,8);
            if(root>=0x10000 && root<0x800000000000ULL-0xe0) {
                memcpy(before,(void*)(uintptr_t)(root+0xd0),16);memcpy(later,(void*)(uintptr_t)(root+0xd0),16);memcpy(&again,image+0x3c078d0,8);
                if(root==again && !memcmp(before,later,16)){out->current_readable=1;out->current_mode=before[8];out->current_phase=before[14];}
            }
        } __except(EXCEPTION_EXECUTE_HANDLER) {out->current_readable=0;}
    }
    if(after>=first){if(after==UINT64_MAX)goto done;first=after+1;}
    for(i=first;i<=sequence && out->count<8;i++)out->events[out->count++]=events[(i-1)%64];
done:ReleaseSRWLockShared(&life_lock);return NR_APPLIED;
}
