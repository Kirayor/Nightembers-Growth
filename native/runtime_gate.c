#define NR_BUILD
#include "runtime_gate.h"
#include "binding_rotation.h"
#include "combo_source.h"
#include "rune_proc.h"
#include <windows.h>
#include <string.h>
#include <stdio.h>

typedef struct slot_entry { uint64_t actor,epoch; uint32_t local; int used; char source[128]; } slot_entry;
typedef struct source_head { uint64_t actor,epoch,revision;char source[128]; } source_head;
static SRWLOCK lock = SRWLOCK_INIT;
static nr_host host;
static int bound, blocked, dispatching;
static nr_operation queue[NR_QUEUE];
static nr_receipt receipts[NR_QUEUE];
static nr_operation history[NR_QUEUE];
static slot_entry slots[NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR];
static source_head heads[NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR];
static uint32_t qhead,qcount,rnext;
static uint64_t highest_ticket;
static uint64_t inflight_ticket;
static int inflight_canceled;
static int projection_kind(uint32_t kind){return kind==NR_EFFECT_UPSERT || kind==NR_EFFECT_REMOVE || kind==NR_ATTACHMENT_REPLACE;}

static void remember(const nr_operation *op,const nr_receipt *r) { uint32_t i=rnext++ % NR_QUEUE;receipts[i]=*r;history[i]=*op; }
void nr_production_log_wait(const char *,int);
/* Rotation may retry every frame. Report a distinct blocker only on change. */
static int report_rotation_wait(const char *stage,int slot,uint64_t epoch) {
    static const char *last_stage;
    static int last_slot;
    static uint64_t last_epoch;
    if(stage!=last_stage || slot!=last_slot || epoch!=last_epoch){
        nr_production_log_wait(stage,slot);
        last_stage=stage;last_slot=slot;last_epoch=epoch;
    }
    return NR_STALE;
}
int nr_gate_rotate_binding(const nr_actor_binding *before,const nr_actor_binding *after,int commit) {
    uint32_t i,remaining=0;int result=NR_STALE;
    if(!before || !after || !after->key || !after->epoch)return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&lock);
    if(!bound || blocked || dispatching || GetCurrentThreadId()!=host.game_thread_id){
        report_rotation_wait("revival_gate_state",(!bound?1:0)|(blocked?2:0)|(dispatching?4:0)|(GetCurrentThreadId()!=host.game_thread_id?8:0),after->epoch);goto done;
    }
    for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++)if(slots[i].used && slots[i].actor==after->key && slots[i].epoch==after->epoch &&
        (slots[i].actor!=before->key || slots[i].epoch!=before->epoch)){
            report_rotation_wait("revival_gate_conflict_slot",(int)slots[i].local,after->epoch);goto done;
        }
    if(commit) {
        for(i=0;i<qcount;i++) {
            nr_operation op=queue[(qhead+i)%NR_QUEUE];
            if(op.actor_key==before->key && op.actor_epoch==before->epoch) {
                nr_receipt receipt={0};receipt.ticket=op.ticket;receipt.status=NR_STALE;remember(&op,&receipt);
            } else queue[(qhead+remaining++)%NR_QUEUE]=op;
        }
        qcount=remaining;
        for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++) {
            if(slots[i].used && slots[i].actor==before->key && slots[i].epoch==before->epoch) {
                if(before->container!=after->container)slots[i].used=0;
                else {slots[i].actor=after->key;slots[i].epoch=after->epoch;}
            }
            if(heads[i].actor==before->key && heads[i].epoch==before->epoch)memset(heads+i,0,sizeof(heads[i]));
        }
    }
    result=NR_APPLIED;
done:ReleaseSRWLockExclusive(&lock);return result;
}
static int same_operation(const nr_operation *a,const nr_operation *b) {
    return a->abi==b->abi && a->kind==b->kind && a->ticket==b->ticket && a->actor_key==b->actor_key &&
        a->actor_epoch==b->actor_epoch && a->item_revision==b->item_revision && a->deadline_ms==b->deadline_ms && a->source_revision==b->source_revision &&
        !strcmp(a->source_key,b->source_key) && a->payload_size==b->payload_size && !memcmp(a->payload,b->payload,a->payload_size);
}
static int receipt_find(uint64_t ticket, nr_receipt *out) {
    uint32_t i;
    for(i=0;i<NR_QUEUE;i++) if(receipts[i].ticket==ticket && ticket) {
        if(out) *out=receipts[i]; return 1;
    }
    return 0;
}
int nr_applied_operation(uint64_t ticket,nr_operation *op,nr_receipt *out) {
    uint32_t i,j;int result=NR_STALE;if(!ticket || !op || !out)return NR_UNSUPPORTED;
    AcquireSRWLockShared(&lock);
    for(i=0;i<NR_QUEUE;i++)if(receipts[i].ticket==ticket && receipts[i].status==NR_APPLIED) {
        for(j=0;j<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;j++)if(heads[j].actor==history[i].actor_key && heads[j].epoch==history[i].actor_epoch &&
            !strcmp(heads[j].source,history[i].source_key) && heads[j].revision==history[i].source_revision)break;
        if(j<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR){*op=history[i];*out=receipts[i];result=NR_APPLIED;}break;
    }
    ReleaseSRWLockShared(&lock);return result;
}
NR_API uint32_t nr_capabilities(void) {
    uint32_t result;
    AcquireSRWLockShared(&lock); result=(bound && !blocked) ? host.proof_flags : 0;
    ReleaseSRWLockShared(&lock); return result;
}
NR_API int nr_admitted_thread(void) {
    int result;AcquireSRWLockShared(&lock);
    result=bound && !blocked && host.proof_flags==NR_REQUIRED_PROOFS && GetCurrentThreadId()==host.game_thread_id;
    ReleaseSRWLockShared(&lock);return result;
}
NR_API int nr_bind(const nr_host *value) {
    int result=NR_UNSUPPORTED;
    if(!value || value->abi!=NR_ABI || value->proof_flags!=NR_REQUIRED_PROOFS || !value->game_thread_id ||
       !value->observe || !value->apply || !value->verify || !value->remove_owned) return result;
    AcquireSRWLockExclusive(&lock);
    if(!bound) {
        host=*value; bound=1; blocked=0; qhead=qcount=rnext=0; highest_ticket=0;
        memset(queue,0,sizeof(queue)); memset(receipts,0,sizeof(receipts)); memset(slots,0,sizeof(slots));memset(heads,0,sizeof(heads));
        result=NR_APPLIED; /* registration receipt only, never a game effect ack */
    }
    ReleaseSRWLockExclusive(&lock); return result;
}
static int fence_locked(uint64_t actor,uint64_t epoch,const char *source,uint64_t revision) {
    uint32_t i;int free_index=-1;
    for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++) {
        if(!heads[i].actor) {if(free_index<0)free_index=(int)i;continue;}
        if(heads[i].actor==actor && heads[i].epoch==epoch && !strcmp(heads[i].source,source)) {
            if(revision<heads[i].revision)return NR_STALE;
            heads[i].revision=revision;return NR_PENDING;
        }
    }
    if(!revision)return NR_PENDING;
    if(free_index<0)return NR_FULL;
    heads[free_index].actor=actor;heads[free_index].epoch=epoch;heads[free_index].revision=revision;strcpy_s(heads[free_index].source,128,source);return NR_PENDING;
}
NR_API int nr_source_fence(uint64_t actor,uint64_t epoch,const char *source,uint64_t revision) {
    int result;
    if(!actor || !epoch || !source || !source[0] || strnlen_s(source,128)>=128 || !revision)return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&lock);result=bound?fence_locked(actor,epoch,source,revision):NR_UNSUPPORTED;ReleaseSRWLockExclusive(&lock);return result;
}
NR_API int nr_submit(const nr_operation *op) {
    int result=NR_PENDING; uint32_t i; nr_receipt old;
    if(!op || op->abi!=NR_ABI || !op->ticket || !op->actor_key || !op->actor_epoch ||
       op->kind<NR_EFFECT_UPSERT || op->kind>NR_DISPLAY_UPDATE || !op->source_key[0] ||
       !memchr(op->source_key,0,sizeof(op->source_key)) || op->payload_size>NR_BLOB) return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&lock);
    if(!bound || blocked) result=NR_UNSUPPORTED;
    else if(projection_kind(op->kind) && fence_locked(op->actor_key,op->actor_epoch,op->source_key,op->source_revision)!=NR_PENDING) result=NR_STALE;
    else if(receipt_find(op->ticket,&old)) {
        for(i=0;i<NR_QUEUE;i++) if(receipts[i].ticket==op->ticket) break;
        result=same_operation(op,&history[i]) ? ((old.status==NR_APPLIED)?NR_ALREADY_APPLIED:(int)old.status) : NR_FAILED;
    }
    else {
        for(i=0;i<qcount;i++) if(queue[(qhead+i)%NR_QUEUE].ticket==op->ticket) break;
        if(i<qcount) result=same_operation(op,&queue[(qhead+i)%NR_QUEUE])?NR_PENDING:NR_FAILED;
        else if(op->ticket<=highest_ticket) result=NR_STALE;
        else if(qcount==NR_QUEUE) result=NR_FULL;
        else { queue[(qhead+qcount++)%NR_QUEUE]=*op; highest_ticket=op->ticket; }
    }
    ReleaseSRWLockExclusive(&lock); return result;
}
NR_API int nr_poll(uint64_t ticket, nr_receipt *out) {
    int found;
    if(!out) return NR_UNSUPPORTED;
    AcquireSRWLockShared(&lock); found=receipt_find(ticket,out); ReleaseSRWLockShared(&lock);
    return found ? (int)out->status : NR_PENDING;
}
void nr_capacity_refuse_pending(void) {
    AcquireSRWLockExclusive(&lock);
    if(bound && !dispatching && GetCurrentThreadId()==host.game_thread_id)while(qcount) {
        nr_operation op=queue[qhead];nr_receipt receipt={0};qhead=(qhead+1)%NR_QUEUE;qcount--;
        receipt.ticket=op.ticket;receipt.status=NR_FULL;receipt.native_slot=UINT32_MAX;remember(&op,&receipt);
    }
    ReleaseSRWLockExclusive(&lock);
}
int nr_reserve_hud_slots(uint64_t actor,uint64_t epoch) {
    uint32_t i,j,needed=35,free_count=0;int result=NR_FULL;
    if(!actor || !epoch)return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&lock);
    if(!bound || blocked || GetCurrentThreadId()!=host.game_thread_id){result=NR_UNSUPPORTED;goto done;}
    for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++) {
        if(!slots[i].used){free_count++;continue;}
        if(slots[i].actor==actor && slots[i].epoch==epoch && slots[i].local>=60 && slots[i].local<95) {
            if(strncmp(slots[i].source,"system:growth-hud:",18)){result=NR_STALE;goto done;}
            needed--;
        }
    }
    if(free_count<needed)goto done;
    for(j=60;j<95;j++) {
        int found=0;uint32_t free_index=UINT32_MAX;
        for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++) {
            if(!slots[i].used && free_index==UINT32_MAX)free_index=i;
            if(slots[i].used && slots[i].actor==actor && slots[i].epoch==epoch && slots[i].local==j)found=1;
        }
        if(!found) {
            slot_entry *entry=slots+free_index;entry->used=1;entry->actor=actor;entry->epoch=epoch;entry->local=j;
            sprintf_s(entry->source,sizeof(entry->source),"system:growth-hud:%u",j-60);
        }
    }
    result=NR_APPLIED;
done:ReleaseSRWLockExclusive(&lock);return result;
}
int nr_reserve_backlash_slots(uint64_t actor,uint64_t epoch) {
    uint32_t i,j,needed=5,free_count=0;int result=NR_FULL;
    if(!actor || !epoch)return NR_UNSUPPORTED;AcquireSRWLockExclusive(&lock);
    if(!bound || blocked || GetCurrentThreadId()!=host.game_thread_id){result=NR_UNSUPPORTED;goto done;}
    for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++) {
        if(!slots[i].used){free_count++;continue;}
        if(slots[i].actor==actor && slots[i].epoch==epoch && slots[i].local>=52 && slots[i].local<57) {
            if(strncmp(slots[i].source,"system:backlash:",16)){result=NR_STALE;goto done;}needed--;
        }
    }
    if(free_count<needed)goto done;
    for(j=52;j<57;j++) {
        uint32_t free_index=UINT32_MAX;int found=0;
        for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++) {
            if(!slots[i].used && free_index==UINT32_MAX)free_index=i;
            if(slots[i].used && slots[i].actor==actor && slots[i].epoch==epoch && slots[i].local==j)found=1;
        }
        if(!found){slot_entry *p=slots+free_index;p->used=1;p->actor=actor;p->epoch=epoch;p->local=j;sprintf_s(p->source,128,"system:backlash:%u",j-52);}
    }
    result=NR_APPLIED;
done:ReleaseSRWLockExclusive(&lock);return result;
}
int nr_reserve_combo_slots(uint64_t actor,uint64_t epoch) {
    uint32_t i,j,needed=3,free_count=0;int result=NR_FULL;
    if(!actor || !epoch)return NR_UNSUPPORTED;AcquireSRWLockExclusive(&lock);
    if(!bound || blocked || GetCurrentThreadId()!=host.game_thread_id){result=NR_UNSUPPORTED;goto done;}
    for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++) {
        if(!slots[i].used){free_count++;continue;}
        if(slots[i].actor==actor && slots[i].epoch==epoch && slots[i].local>=57 && slots[i].local<60) {
            if(strncmp(slots[i].source,"system:combo:",13)){result=NR_STALE;goto done;}needed--;
        }
    }
    if(free_count<needed)goto done;
    for(j=57;j<60;j++) {
        uint32_t free_index=UINT32_MAX;int found=0;
        for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++) {
            if(!slots[i].used && free_index==UINT32_MAX)free_index=i;
            if(slots[i].used && slots[i].actor==actor && slots[i].epoch==epoch && slots[i].local==j)found=1;
        }
        if(!found){slot_entry *p=slots+free_index;p->used=1;p->actor=actor;p->epoch=epoch;p->local=j;sprintf_s(p->source,128,"system:combo:%u",j-57);}
    }
    result=NR_APPLIED;
done:ReleaseSRWLockExclusive(&lock);return result;
}
int nr_reserve_rune_proc_slot(uint64_t actor,uint64_t epoch) {
    uint32_t i,free_index=UINT32_MAX;int result=NR_FULL;
    if(!actor || !epoch)return NR_UNSUPPORTED;AcquireSRWLockExclusive(&lock);
    if(!bound || blocked || GetCurrentThreadId()!=host.game_thread_id){result=NR_UNSUPPORTED;goto done;}
    for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++) {
        if(!slots[i].used && free_index==UINT32_MAX)free_index=i;
        if(slots[i].used && slots[i].actor==actor && slots[i].epoch==epoch && slots[i].local==NR_RUNE_PROC_SLOT) {
            result=!strcmp(slots[i].source,"system:rune-proc")?NR_APPLIED:NR_STALE;goto done;
        }
    }
    if(free_index!=UINT32_MAX) {
        slot_entry *p=slots+free_index;p->used=1;p->actor=actor;p->epoch=epoch;p->local=NR_RUNE_PROC_SLOT;
        strcpy_s(p->source,sizeof(p->source),"system:rune-proc");result=NR_APPLIED;
    }
 done:ReleaseSRWLockExclusive(&lock);return result;
}
int nr_reserve_marker_slot(uint64_t actor,uint64_t epoch) {
    uint32_t i,free_index=UINT32_MAX;int result=NR_FULL;
    if(!actor || !epoch)return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&lock);
    if(!bound || blocked || GetCurrentThreadId()!=host.game_thread_id){result=NR_UNSUPPORTED;goto done;}
    for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++) {
        if(!slots[i].used){if(free_index==UINT32_MAX)free_index=i;continue;}
        if(slots[i].actor==actor && slots[i].epoch==epoch && slots[i].local==95) {
            result=!strcmp(slots[i].source,"system:controlled-kill-marker")?NR_ALREADY_APPLIED:NR_STALE;goto done;
        }
    }
    if(free_index!=UINT32_MAX) {
        slot_entry *entry=slots+free_index;entry->used=1;entry->actor=actor;entry->epoch=epoch;entry->local=95;
        strcpy_s(entry->source,sizeof(entry->source),"system:controlled-kill-marker");result=NR_APPLIED;
    }
done:ReleaseSRWLockExclusive(&lock);return result;
}
NR_API int nr_cancel_ticket(uint64_t ticket) {
    uint32_t i,remaining=0;nr_receipt receipt={0};nr_operation canceled={0};
    if(!ticket)return NR_UNSUPPORTED;
    AcquireSRWLockExclusive(&lock);
    if(inflight_ticket==ticket){inflight_canceled=1;ReleaseSRWLockExclusive(&lock);return NR_UNCERTAIN;}
    if(receipt_find(ticket,&receipt)){ReleaseSRWLockExclusive(&lock);return (int)receipt.status;}
    for(i=0;i<qcount;i++) {
        nr_operation op=queue[(qhead+i)%NR_QUEUE];
        if(op.ticket==ticket){canceled=op;}
        else queue[(qhead+remaining++)%NR_QUEUE]=op;
    }
    qcount=remaining;receipt.ticket=ticket;receipt.status=NR_STALE;canceled.ticket=ticket;remember(&canceled,&receipt);
    if(ticket>highest_ticket)highest_ticket=ticket;
    ReleaseSRWLockExclusive(&lock);return NR_STALE;
}
static int slot_for(const nr_operation *op, int create) {
    uint32_t i,j,actor_count=0,local=0; int free_index=-1; uint64_t actors[NR_MAX_ACTORS]={0};
    for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++) {
        if(!slots[i].used) { if(free_index<0) free_index=(int)i; continue; }
        if(slots[i].actor==op->actor_key && slots[i].epoch==op->actor_epoch && !strcmp(slots[i].source,op->source_key)) return (int)i;
        for(j=0;j<actor_count;j++) if(actors[j]==slots[i].actor) break;
        if(j==actor_count && actor_count<NR_MAX_ACTORS) actors[actor_count++]=slots[i].actor;
    }
    if(!create) return -1;
    for(j=0;j<actor_count;j++) if(actors[j]==op->actor_key) break;
    if((j==actor_count && actor_count==NR_MAX_ACTORS) || free_index<0) return -1;
    for(local=0;local<NR_SLOTS_PER_ACTOR;local++) {
        for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++)
            if(slots[i].used && slots[i].actor==op->actor_key && slots[i].local==local) break;
        if(i==NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR) break;
    }
    if(local==NR_SLOTS_PER_ACTOR) return -1;
    slots[free_index].used=1; slots[free_index].actor=op->actor_key; slots[free_index].epoch=op->actor_epoch;
    slots[free_index].local=local; strcpy_s(slots[free_index].source,128,op->source_key); return free_index;
}
NR_API int nr_on_phase(uint64_t now_ms) {
    nr_operation op; nr_receipt result; nr_snapshot before,after; int index=-1,ok,created=0,canceled=0;
    AcquireSRWLockExclusive(&lock);
    if(!bound || blocked || dispatching || GetCurrentThreadId()!=host.game_thread_id) {
        if(bound && GetCurrentThreadId()!=host.game_thread_id) blocked=1;
        ReleaseSRWLockExclusive(&lock); return NR_UNSUPPORTED;
    }
    if(!qcount) { ReleaseSRWLockExclusive(&lock); return NR_PENDING; }
    op=queue[qhead];qhead=(qhead+1)%NR_QUEUE;qcount--;dispatching=1;inflight_ticket=op.ticket;inflight_canceled=0;
    memset(&result,0,sizeof(result));result.ticket=op.ticket;result.status=NR_STALE;result.native_slot=UINT32_MAX;
    if(projection_kind(op.kind) && fence_locked(op.actor_key,op.actor_epoch,op.source_key,op.source_revision)!=NR_PENDING) {
        remember(&op,&result);dispatching=0;inflight_ticket=0;ReleaseSRWLockExclusive(&lock);return NR_STALE;
    }
    ReleaseSRWLockExclusive(&lock);
    memset(&before,0,sizeof(before));memset(&after,0,sizeof(after));
    if(op.deadline_ms && now_ms>=op.deadline_ms) goto done;
    if(!host.observe(host.context,&op,&before) || before.size>NR_BLOB || before.actor_key!=op.actor_key ||
       before.actor_epoch!=op.actor_epoch || (op.item_revision && before.item_revision!=op.item_revision)) goto done;
    AcquireSRWLockExclusive(&lock);
    index=slot_for(&op,0);
    if(op.kind==NR_EFFECT_UPSERT && index<0) { index=slot_for(&op,1);created=index>=0; }
    if(op.kind==NR_EFFECT_UPSERT && index<0) result.status=NR_FULL;
    if(index>=0) result.native_slot=slots[index].local;
    canceled=inflight_canceled;if(canceled)result.status=NR_STALE;
    ReleaseSRWLockExclusive(&lock);
    if(result.status==NR_FULL || canceled) goto done;
    ok=host.apply(host.context,&op,result.native_slot,&before);
    if(ok==-NR_STALE){result.status=NR_STALE;goto done;}
    if(ok==-NR_UNSUPPORTED){result.status=NR_UNSUPPORTED;goto done;}
    if(ok==-NR_FULL){result.status=NR_FULL;goto done;}
    if(ok<=0) { result.status=NR_UNCERTAIN;goto done; }
    if(!host.observe(host.context,&op,&after) || after.size>NR_BLOB || after.actor_key!=before.actor_key ||
       after.actor_epoch!=before.actor_epoch || after.item_revision!=before.item_revision ||
       !host.verify(host.context,&op,&before,&after)) { result.status=NR_UNCERTAIN;goto done; }
    result.status=NR_APPLIED;result.observed=after;
done:
    AcquireSRWLockExclusive(&lock);
    /* Keep an uncertain projection's slot reserved for its owner. Never
     * replay that ticket, or stop independent listeners because of it.
     * Shared state / thread and resource failures still fail closed. */
    if(result.status==NR_UNCERTAIN && op.kind!=NR_AILMENT_ADD &&
       !(index>=0 && (op.kind==NR_EFFECT_UPSERT || op.kind==NR_EFFECT_REMOVE))) blocked=1;
    if(index>=0 && ((created && result.status!=NR_APPLIED && result.status!=NR_UNCERTAIN) ||
                   (op.kind==NR_EFFECT_REMOVE && result.status==NR_APPLIED))) slots[index].used=0;
    remember(&op,&result);dispatching=0;inflight_ticket=0;ReleaseSRWLockExclusive(&lock);return (int)result.status;
}
NR_API int nr_shutdown_on_phase(void) {
    uint32_t i;int failed=0;
    AcquireSRWLockExclusive(&lock);
    if(!bound) { ReleaseSRWLockExclusive(&lock);return NR_APPLIED; }
    if(dispatching || GetCurrentThreadId()!=host.game_thread_id) { ReleaseSRWLockExclusive(&lock);return NR_UNSUPPORTED; }
    dispatching=1;ReleaseSRWLockExclusive(&lock);
    for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++) if(slots[i].used) {
        if(host.remove_owned(host.context,slots[i].actor,slots[i].epoch,slots[i].source,slots[i].local)) slots[i].used=0;
        else failed=1;
    }
    AcquireSRWLockExclusive(&lock);dispatching=0;
    if(failed) blocked=1;
    else { bound=0;blocked=0;qcount=0;memset(&host,0,sizeof(host)); }
    ReleaseSRWLockExclusive(&lock);return failed?NR_UNCERTAIN:NR_APPLIED;
}
NR_API int nr_invalidate_actor_on_phase(uint64_t actor,uint64_t epoch,int destroyed) {
    uint32_t i,remaining=0;int failed=0;
    AcquireSRWLockExclusive(&lock);
    if(!bound || dispatching || GetCurrentThreadId()!=host.game_thread_id) { ReleaseSRWLockExclusive(&lock);return NR_UNSUPPORTED; }
    dispatching=1;ReleaseSRWLockExclusive(&lock);
    for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++) if(slots[i].used && slots[i].actor==actor && slots[i].epoch==epoch) {
        if(destroyed || host.remove_owned(host.context,actor,epoch,slots[i].source,slots[i].local))slots[i].used=0;
        else failed=1;
    }
    AcquireSRWLockExclusive(&lock);
    for(i=0;i<qcount;i++) {
        nr_operation op=queue[(qhead+i)%NR_QUEUE];
        if(op.actor_key==actor && op.actor_epoch==epoch) {
            nr_receipt receipt={0};receipt.ticket=op.ticket;receipt.status=NR_STALE;remember(&op,&receipt);
        } else queue[(qhead+remaining++)%NR_QUEUE]=op;
    }
    qcount=remaining;dispatching=0;if(failed)blocked=1;
    for(i=0;i<NR_MAX_ACTORS*NR_ISOLATED_SLOTS_PER_ACTOR;i++)if(heads[i].actor==actor && heads[i].epoch==epoch)memset(&heads[i],0,sizeof(heads[i]));
    ReleaseSRWLockExclusive(&lock);return failed?NR_UNCERTAIN:NR_APPLIED;
}
