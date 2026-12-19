#define NR_BUILD
#include "flask_source.h"
#include "rune_proc.h"
#include "growth_hud.h"
#include "transfer_source.h"
#include "pickup_observation.h"
#include "inventory_observation.h"
#include "combo_source.h"
#include "backlash_source.h"
#include "effect_probe.h"
#include "native_ipc.h"
#include "team_observation.h"
#include "native_hook.h"
#include "bootstrap.h"
#include "properties.h"
#include "runtime_feed.h"
#include "inventory_provider.h"
#include "lineage_capture.h"
#include "creation_receipts.h"
#include "launch_origin.h"
#include "lifecycle_source.h"
#include "production_host.h"
#include "kill_marker.h"
#ifndef NR_NO_EQUIPMENT_CENSUS
#include "existing_equipment.h"
#endif
#include "growth_feedback.h"
#include "general_effects.h"
#include "native_ordinary.h"
#include <windows.h>
#include <sddl.h>
#include <stdio.h>
#include <string.h>

static HANDLE worker,pipe,ready;
static DWORD worker_error;
static volatile LONG stopping;
static int observation_only;
static wchar_t name[200];
static PSECURITY_DESCRIPTOR security;
static int exact_read(void *data,DWORD size) {
    unsigned char *p=data;DWORD got;
    while(size) { if(!ReadFile(pipe,p,size,&got,NULL) || !got)return 0;p+=got;size-=got; }return 1;
}
static int exact_write(const void *data,DWORD size) {
    const unsigned char *p=data;DWORD sent;
    while(size) { if(!WriteFile(pipe,p,size,&sent,NULL) || !sent)return 0;p+=sent;size-=sent; }return 1;
}
static DWORD WINAPI run_pipe(void *unused) {
    SECURITY_ATTRIBUTES sa={sizeof(sa),NULL,FALSE};nr_rpc_header header;unsigned char buffer[sizeof(nr_operation)];
    (void)unused;sa.lpSecurityDescriptor=security;
    while(!InterlockedCompareExchange(&stopping,0,0)) {
        pipe=CreateNamedPipeW(name,PIPE_ACCESS_DUPLEX,PIPE_TYPE_BYTE|PIPE_READMODE_BYTE|PIPE_WAIT|PIPE_REJECT_REMOTE_CLIENTS,
                             1,65536,65536,1000,&sa);
        if(pipe==INVALID_HANDLE_VALUE) {worker_error=GetLastError();pipe=NULL;SetEvent(ready);break;}
        SetEvent(ready);
        if(ConnectNamedPipe(pipe,NULL) || GetLastError()==ERROR_PIPE_CONNECTED) {
            while(!InterlockedCompareExchange(&stopping,0,0) && exact_read(&header,sizeof(header))) {
                uint32_t status=NR_UNSUPPORTED;nr_receipt receipt={0};
                if(header.magic!=NR_RPC_MAGIC || header.abi!=NR_ABI || header.size>sizeof(buffer)) break;
                if(header.size && !exact_read(buffer,header.size))break;
                if(observation_only && header.command!=NR_RPC_INFO && header.command!=NR_RPC_BOOTSTRAP &&
                   header.command!=NR_RPC_CAPTURE_STOP && header.command!=NR_RPC_CAPTURE_STATUS && header.command!=NR_RPC_LINEAGE_RESULTS && header.command!=52) {
                    header.size=4;if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                    continue;
                }
                if(header.command==NR_RPC_INFO && header.size==0) {
                    uint32_t info[4]={NR_ABI,0,sizeof(nr_operation),sizeof(nr_receipt)};info[1]=nr_capabilities();
                    header.size=sizeof(info);if(!exact_write(&header,sizeof(header)) || !exact_write(info,sizeof(info)))break;
                } else if(header.command==NR_RPC_SUBMIT && header.size==sizeof(nr_operation)) {
                    nr_operation op;memcpy(&op,buffer,sizeof(op));status=(uint32_t)nr_submit(&op);
                    header.size=4;if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==NR_RPC_POLL && header.size==8) {
                    uint64_t ticket;memcpy(&ticket,buffer,8);receipt.status=(uint32_t)nr_poll(ticket,&receipt);receipt.ticket=ticket;
                    header.size=sizeof(receipt);if(!exact_write(&header,sizeof(header)) || !exact_write(&receipt,sizeof(receipt)))break;
                } else if(header.command==NR_RPC_PROBE && header.size==8) {
                    uint64_t after;nr_entry_observation observations[256];uint32_t count;
                    memcpy(&after,buffer,8);count=nr_hook_read(observations,256,after);header.size=count*sizeof(observations[0]);
                    if(!exact_write(&header,sizeof(header)) || (header.size && !exact_write(observations,header.size)))break;
                } else if(header.command==NR_RPC_INVOCATIONS && header.size==8) {
                    uint64_t after;nr_raw_invocation observations[256];uint32_t count;
                    memcpy(&after,buffer,8);count=nr_hook_invocations(observations,256,after);header.size=count*sizeof(observations[0]);
                    if(!exact_write(&header,sizeof(header)) || (header.size && !exact_write(observations,header.size)))break;
                } else if(header.command==NR_RPC_RUNTIME && header.size==8) {
                    uint64_t after;nr_runtime_packet out;memcpy(&after,buffer,8);(void)nr_runtime_read(after,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==NR_RPC_RUNTIME_STOP && header.size==0) {
                    status=(uint32_t)nr_runtime_request_stop();header.size=4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==NR_RPC_INVENTORY_EVIDENCE && header.size==0) {
                    nr_inventory_provider_status out;(void)nr_inventory_provider_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==47 && header.size==0) {
                    nr_combo_status out;(void)nr_combo_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==60 && header.size==400 && !buffer[399]) {
                    nr_rescue_exchange out;uint64_t lobby,session;
                    memcpy(&lobby,buffer,8);memcpy(&session,buffer+8,8);
                    nr_rescue_lobby(lobby,session,(const char*)buffer+16,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==53 && header.size==0) {
                    nr_redirector_origin out;(void)nr_redirector_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==52 && header.size==0) {
                    nr_team_observation out;(void)nr_team_observation_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==51 && header.size==0) {
                    nr_grace_counter_packet out;(void)nr_provider_grace_counter_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==50 && header.size==8) {
                    nr_growth_packet out;uint64_t after;memcpy(&after,buffer,8);(void)nr_growth_read(after,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==50 && header.size==sizeof(nr_growth_ack)) {
                    nr_growth_ack q;memcpy(&q,buffer,sizeof(q));status=(uint32_t)nr_growth_acknowledge(&q);header.size=4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==49 && header.size==8) {
                    nr_rune_proc_packet out;uint64_t after;memcpy(&after,buffer,8);(void)nr_rune_proc_read(after,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==49 && header.size==sizeof(nr_marker_ack)) {
                    nr_marker_ack q;memcpy(&q,buffer,sizeof(q));status=(uint32_t)nr_rune_proc_acknowledge(&q);header.size=4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==48 && header.size==0) {
                    nr_backlash_status out;(void)nr_backlash_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==46 && header.size==sizeof(nr_inventory_observation_request)) {
                    nr_inventory_observation_request q;nr_inventory_observation_packet out;memcpy(&q,buffer,sizeof(q));
                    status=(uint32_t)nr_inventory_observation_read(&q,&out);header.size=status==NR_APPLIED?sizeof(out):4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(status==NR_APPLIED?(void*)&out:(void*)&status,header.size))break;
                } else if(header.command==59 && header.size==sizeof(nr_creation_skill_query)) {
                    nr_creation_skill_query q;struct {uint32_t status;int32_t skill;} reply={NR_STALE,-1};
                    memcpy(&q,buffer,sizeof(q));reply.status=(uint32_t)nr_creation_skill_read(&q,&reply.skill);header.size=sizeof(reply);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&reply,sizeof(reply)))break;
                } else if(header.command==58 && header.size==sizeof(nr_pickup_ack)) {
                    nr_pickup_ack q;memcpy(&q,buffer,sizeof(q));status=(uint32_t)nr_pickup_observations_acknowledge(&q);header.size=4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==45 && header.size==8) {
                    nr_pickup_observation_packet out;uint64_t after;memcpy(&after,buffer,8);(void)nr_pickup_observations_read(after,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==43 && header.size==8) {
                    nr_transfer_packet out;uint64_t after;memcpy(&after,buffer,8);(void)nr_transfer_read(after,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==44 && header.size==sizeof(nr_transfer_ack)) {
                    nr_transfer_ack q;memcpy(&q,buffer,sizeof(q));status=(uint32_t)nr_transfer_acknowledge(&q);header.size=4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==41 && header.size==sizeof(nr_hud_request)) {
                    nr_hud_request q;memcpy(&q,buffer,sizeof(q));status=(uint32_t)nr_hud_enqueue(&q);header.size=4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==42 && header.size==0) {
                    nr_hud_status out;(void)nr_hud_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==39 && header.size==8) {
                    nr_flask_packet out;uint64_t after;memcpy(&after,buffer,8);(void)nr_flask_read(after,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==40 && header.size==sizeof(nr_marker_ack)) {
                    nr_marker_ack ack;memcpy(&ack,buffer,sizeof(ack));status=(uint32_t)nr_flask_acknowledge(&ack);header.size=4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==38 && header.size==0) {
                    nr_native_ordinary_status out;(void)nr_native_ordinary_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==38 && header.size==4) {
                    int32_t attachment;unsigned char out[72]={0};memcpy(&attachment,buffer,4);
                    status=(uint32_t)nr_native_ordinary_loaded_row(attachment,out+4);memcpy(out,&status,4);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(out,sizeof(out)))break;
                } else if(header.command==37 && header.size==0) {
                    nr_general_status out;(void)nr_general_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==35 && header.size==sizeof(nr_feedback_request)) {
                    nr_feedback_request request;nr_feedback_receipt out;memcpy(&request,buffer,sizeof(request));(void)nr_feedback_request_once(&request,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==36 && header.size==8) {
                    uint64_t call;nr_feedback_receipt out;memcpy(&call,buffer,8);(void)nr_feedback_read(call,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==32 && header.size==8) {
                    nr_marker_packet out;uint64_t after;memcpy(&after,buffer,8);(void)nr_marker_read(after,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==33 && header.size==sizeof(nr_marker_ack)) {
                    nr_marker_ack ack;memcpy(&ack,buffer,sizeof(ack));status=(uint32_t)nr_marker_acknowledge(&ack);header.size=4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==30 && header.size==0) {
                    nr_production_status out;(void)nr_production_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==31 && header.size==sizeof(nr_production_claim)) {
                    nr_production_claim claim;memcpy(&claim,buffer,sizeof(claim));status=(uint32_t)nr_production_journal(&claim);header.size=4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==29 && header.size==0) {
                    nr_scheduler_diagnostic out;(void)nr_scheduler_diagnose(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==28 && header.size==8) {
                    static nr_effect_bulk_packet out;uint64_t after;memcpy(&after,buffer,8);(void)nr_effect_probe_read_bulk(after,&out);
                    header.size=(uint32_t)sizeof(out.header)+out.header.count*(uint32_t)sizeof(nr_effect_trace);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,header.size))break;
                } else if(header.command==26 && header.size==8) {
                    uint64_t after;nr_effect_packet out;memcpy(&after,buffer,8);(void)nr_effect_probe_read(after,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==27 && header.size==0) {
                    nr_item_object_status out;(void)nr_item_object_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==25 && header.size==0) {
                    nr_equipment_source out;(void)nr_provider_equipment_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
#ifndef NR_NO_EQUIPMENT_CENSUS
                } else if(header.command==34 && header.size==0) {
                    nr_existing_equipment out;(void)nr_existing_equipment_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
#endif
                } else if(header.command==24 && header.size==4) {
                    uint32_t cursor;nr_current_items out;memcpy(&cursor,buffer,4);status=(uint32_t)nr_creation_items_read(cursor,&out);header.size=status==NR_APPLIED?sizeof(out):4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(status==NR_APPLIED?(void*)&out:(void*)&status,header.size))break;
                } else if(header.command==23 && header.size==0) {
                    nr_creation_stream out;(void)nr_creation_stream_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==23 && header.size==sizeof(nr_creation_ack)) {
                    nr_creation_ack ack;memcpy(&ack,buffer,sizeof(ack));status=(uint32_t)nr_creation_acknowledge(&ack);header.size=4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==22 && header.size==0) {
                    nr_actor_source out;(void)nr_provider_actor_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==21 && header.size==8) {
                    uint64_t after;nr_lifecycle_packet out;memcpy(&after,buffer,8);(void)nr_lifecycle_read(after,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==20 && header.size==0) {
                    nr_launch_origin out;(void)nr_origin_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==19 && header.size==8) {
                    uint64_t after;nr_creation_sources_packet out;memcpy(&after,buffer,8);(void)nr_creation_sources_read(after,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==NR_RPC_CREATION_RECEIPTS && header.size==8) {
                    uint64_t after;nr_creation_packet out;memcpy(&after,buffer,8);(void)nr_creation_read(after,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==NR_RPC_CREATION_AGREE && header.size==sizeof(nr_creation_claim)) {
                    nr_creation_claim claim;memcpy(&claim,buffer,sizeof(claim));status=(uint32_t)nr_creation_agree(&claim);header.size=4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==NR_RPC_LINEAGE_RESULTS && header.size==8) {
                    uint64_t after;nr_lineage_record out[32];nr_lineage_page_info info;uint32_t count;memcpy(&after,buffer,8);
                    count=nr_hook_lineage_results(out,32,after,&info);header.size=sizeof(info)+count*sizeof(out[0]);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&info,sizeof(info)) || (count && !exact_write(out,count*sizeof(out[0]))))break;
                } else if(header.command==NR_RPC_CANCEL && header.size==8) {
                    uint64_t ticket;memcpy(&ticket,buffer,8);status=(uint32_t)nr_cancel_ticket(ticket);header.size=4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==NR_RPC_RESULTS && header.size==8) {
                    uint64_t after;nr_call_result observations[128];uint32_t count;
                    memcpy(&after,buffer,8);count=nr_hook_results(observations,128,after);header.size=count*sizeof(observations[0]);
                    if(!exact_write(&header,sizeof(header)) || (header.size && !exact_write(observations,header.size)))break;
                } else if(header.command==NR_RPC_CAPTURE_STOP && header.size==0) {
                    (void)nr_hook_capture_request_stop();status=(uint32_t)nr_hook_capture_poll_stop();header.size=4;
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else if(header.command==NR_RPC_CAPTURE_STATUS && header.size==0) {
                    nr_capture_status out;(void)nr_hook_capture_status(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==NR_RPC_PROPERTIES && header.size==8) {
                    uint64_t actor;nr_property_snapshot out={0};memcpy(&actor,buffer,8);(void)nr_properties_cached(actor,&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==NR_RPC_BOOTSTRAP && header.size==0) {
                    nr_bootstrap_observation out;nr_bootstrap_read(&out);header.size=sizeof(out);
                    if(!exact_write(&header,sizeof(header)) || !exact_write(&out,sizeof(out)))break;
                } else if(header.command==NR_RPC_FENCE && header.size==24+128) {
                    uint64_t actor,epoch,revision;char source[128];
                    memcpy(&actor,buffer,8);memcpy(&epoch,buffer+8,8);memcpy(&revision,buffer+16,8);memcpy(source,buffer+24,128);
                    status=(uint32_t)nr_source_fence(actor,epoch,source,revision);
                    header.size=4;if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                } else {
                    header.size=4;if(!exact_write(&header,sizeof(header)) || !exact_write(&status,4))break;
                }
            }
        }
        DisconnectNamedPipe(pipe);CloseHandle(pipe);pipe=NULL;
    }
    return 0;
}
static int ipc_start(const wchar_t *pipe_name,int readonly) {
    HANDLE token=NULL;DWORD length=0;TOKEN_USER *user=NULL;LPWSTR sid=NULL,app_sid=NULL;wchar_t descriptor[768];
    TOKEN_APPCONTAINER_INFORMATION *app=NULL;
    if(worker || !pipe_name || (wcsncmp(pipe_name,L"\\\\.\\pipe\\Nightembers-",21) && wcsncmp(pipe_name,L"\\\\.\\pipe\\LOCAL\\Nightembers-",27)) || wcslen(pipe_name)>=200)return NR_UNSUPPORTED;
    if(!OpenProcessToken(GetCurrentProcess(),TOKEN_QUERY,&token))return NR_FAILED;
    GetTokenInformation(token,TokenUser,NULL,0,&length);user=HeapAlloc(GetProcessHeap(),0,length);
    if(!user || !GetTokenInformation(token,TokenUser,user,length,&length) || !ConvertSidToStringSidW(user->User.Sid,&sid)) {
        if(user)HeapFree(GetProcessHeap(),0,user);CloseHandle(token);return NR_FAILED;
    }
    length=0;GetTokenInformation(token,TokenAppContainerSid,NULL,0,&length);
    if(length) {
        app=HeapAlloc(GetProcessHeap(),HEAP_ZERO_MEMORY,length);
        if(app && GetTokenInformation(token,TokenAppContainerSid,app,length,&length) && app->TokenAppContainer)
            (void)ConvertSidToStringSidW(app->TokenAppContainer,&app_sid);
    }
    if(app_sid)swprintf_s(descriptor,768,L"D:P(A;;GA;;;%s)(A;;GA;;;%s)",sid,app_sid);
    else swprintf_s(descriptor,768,L"D:P(A;;GA;;;%s)",sid);
    if(app_sid)LocalFree(app_sid);if(app)HeapFree(GetProcessHeap(),0,app);
    LocalFree(sid);HeapFree(GetProcessHeap(),0,user);CloseHandle(token);
    if(!ConvertStringSecurityDescriptorToSecurityDescriptorW(descriptor,SDDL_REVISION_1,&security,NULL))return NR_FAILED;
    wcscpy_s(name,200,pipe_name);InterlockedExchange(&stopping,0);worker_error=0;observation_only=readonly;
    ready=CreateEventW(NULL,TRUE,FALSE,NULL);
    if(!ready){LocalFree(security);security=NULL;return NR_FAILED;}
    worker=CreateThread(NULL,0,run_pipe,NULL,0,NULL);
    if(!worker){CloseHandle(ready);ready=NULL;LocalFree(security);security=NULL;return NR_FAILED;}
    if(WaitForSingleObject(ready,1000)!=WAIT_OBJECT_0 || worker_error) { (void)nr_ipc_stop();return NR_FAILED; }
    return NR_PENDING;
}
NR_API int nr_ipc_start(const wchar_t *pipe_name) {return ipc_start(pipe_name,0);}
NR_API int nr_ipc_start_observer(const wchar_t *pipe_name) {return ipc_start(pipe_name,1);}
NR_API uint32_t nr_ipc_last_error(void) { return worker_error; }
NR_API int nr_ipc_stop(void) {
    DWORD waited;HANDLE wake;
    if(!worker)return NR_APPLIED;
    InterlockedExchange(&stopping,1);CancelSynchronousIo(worker);
    /* Closing the last client can race the next ConnectNamedPipe: canceling
     * before it begins does not cancel that future wait. Wake our own endpoint
     * while repeatedly canceling only this worker's pending I/O. */
    for(waited=0;waited<3000;waited+=50) {
        if(WaitForSingleObject(worker,0)==WAIT_OBJECT_0)break;
        wake=CreateFileW(name,GENERIC_READ|GENERIC_WRITE,0,NULL,OPEN_EXISTING,0,NULL);
        if(wake!=INVALID_HANDLE_VALUE)CloseHandle(wake);
        CancelSynchronousIo(worker);
        if(WaitForSingleObject(worker,50)==WAIT_OBJECT_0)break;
    }
    if(WaitForSingleObject(worker,0)!=WAIT_OBJECT_0)return NR_UNCERTAIN;
    CloseHandle(worker);worker=NULL;CloseHandle(ready);ready=NULL;LocalFree(security);security=NULL;return NR_APPLIED;
}
