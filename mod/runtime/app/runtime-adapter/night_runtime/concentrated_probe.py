"""One session: phase evidence, raw items/modules, and labeled native observations."""
import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

from .protocol import ROOT,canonical
from .host_probe import capture_host


def _window_observation(native,effects):
    scheduler=native.get('bootstrap',{}).get('scheduler') or {};actor=native.get('native_actor_source') or {};equipment=native.get('native_equipment_source') or {}
    identity=(actor.get('actor'),actor.get('epoch'));stamp=native.get('read_uptime_ms',(effects.get('capture') or {}).get('read_ms',0))
    fresh=lambda value:type(value) is int and value>0 and 0<=stamp-value<=1000
    usable=(scheduler.get('invocations',0)>0 and scheduler.get('group_matches')==1 and not scheduler.get('thread_changes') and not scheduler.get('canceled')
        and fresh(scheduler.get('last_uptime_ms')) and actor.get('status')==1 and equipment.get('hp_status')==1
        and fresh(equipment.get('read_ms')) and (equipment.get('actor'),equipment.get('actor_epoch'))==identity)
    return identity,usable


def record(output,*,seconds=180,collector=None,actor=None,invocations=False,require_lineage=False,require_lifecycle=False,require_effects=False):
    if not 1<=seconds<=300:raise ValueError("probe seconds must be 1..300")
    if require_effects:require_lifecycle=True
    if require_lifecycle:require_lineage=True;invocations=True
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(ROOT/"reinforcement-flow"))
    from capture_runtime import capture
    latest=queue.Queue(maxsize=8);child=None
    if collector:
        child=subprocess.Popen([str(Path(collector).resolve())],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding="utf-8",creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        def pump():
            for line in child.stdout:
                try:value=json.loads(line)
                except ValueError:continue
                try:latest.put_nowait(value)
                except queue.Full:
                    try:latest.get_nowait()
                    except queue.Empty:pass
        threading.Thread(target=pump,daemon=True).start()
    start=time.monotonic();count=0;hint=None;result_cursors={};lineage_cursors={};lineage_stopped=False
    last_lineage=None;lineage_gaps=[];sampling_error=None;last_effect=None;effect_cursors={};effect_gaps=[];effect_prefix=None;window_ready=False;window_actor=None;usable_samples=0
    window_was_ready=False;window_invalidated=None
    def invalidate_window(reason):
        nonlocal window_ready,window_invalidated
        if window_was_ready and window_invalidated is None:
            window_ready=False;window_invalidated='effect_window_invalidated:'+reason
            print(canonical({'status':'effect_window_invalidated','reason':reason,'game_applied':False}),flush=True)
    try:
        with (output/"native-timeline.jsonl").open("w",encoding="utf-8") as stream:
            while time.monotonic()-start<seconds:
                while not latest.empty():
                    value=latest.get_nowait()
                    if value.get("status")=="ok":hint=(time.monotonic(),value)
                raw=None
                try:
                    # Collector addresses are hints only and accepted for a
                    # bounded raw module read; never promoted to actor identity.
                    raw=capture(actor=actor)
                    if hint and time.monotonic()-hint[0]<2 and hint[1].get("pid")==raw["process"]["pid"]:
                        raw=capture(actor=hint[1].get("actor"));raw["sequential_actor_effect_hint"]=hint[1]
                    try:
                        key=(raw['process']['pid'],raw['process']['process_started'])
                        if require_lineage and last_lineage and key!=last_lineage['key']:raise RuntimeError('lineage_process_generation_changed')
                        options={'require_lifecycle':True} if require_lifecycle else {}
                        if require_effects:options.update(require_effects=True,after_effect=effect_cursors.get(key))
                        raw["native_host"]=capture_host(raw["process"],invocations=invocations,after_result=result_cursors.get(key,0),after_lineage=lineage_cursors.get(key,0),**options)
                        paired=raw['native_host'].get('paired_results',{})
                        if paired.get('status')=='raw-evidence':result_cursors[key]=paired['next_sequence']
                        lineage=raw['native_host'].get('lineage_results',{})
                        if lineage.get('status')=='raw-evidence':lineage_cursors[key]=lineage['next_sequence']
                        effects=raw['native_host'].get('effect_results',{})
                        if require_effects and effects.get('status')=='raw-evidence':
                            if last_effect and effects['capture']['epoch']!=last_effect['packet']['capture']['epoch']:raise RuntimeError('effect_capture_epoch_changed')
                            effect_cursors[key]=effects['next_sequence']
                            last_effect={'process':dict(raw['process']),'packet':effects}
                            effect_gaps.extend(effects['missing_sequence_ranges'])
                            if effects.get('missing_prefix'):effect_prefix=effects['missing_prefix']
                            native=raw['native_host'];actor_now,usable=_window_observation(native,effects)
                            if usable and window_actor is None:window_actor=actor_now
                            usable_samples=usable_samples+1 if usable else 0
                            if window_actor is not None and actor_now!=window_actor:raise RuntimeError('effect_window_actor_changed')
                            if window_ready and not usable:raise RuntimeError('scheduler_actor_or_hp_unavailable_after_ready')
                            if not window_ready and usable_samples>=2 and count>=2 and not effect_gaps and native.get('status')!='unavailable':
                                window_ready=window_was_ready=True;print(canonical({'status':'effect_window_ready','pid':key[0],'epoch':effects['capture']['epoch'],'history_complete':False,'game_applied':False}),flush=True)
                        if require_lineage:
                            mode=lineage.get('capture') or {}
                            running=all(mode.get(field)==1 for field in ('installed','tracking','lineage_mode'))
                            if not running and count==0:raise RuntimeError('lineage_capture_not_running:'+str(lineage.get('reason','load the explicit lineage host before collecting')))
                            if not running and not lineage_stopped:
                                lineage_stopped=True;print(canonical({'status':'lineage_capture_stopped','pid':key[0],'verified_semantics':False}),flush=True)
                            if count==0 and raw['native_host'].get('status')!='unavailable':print(canonical({'status':'effect_capture_ready' if require_effects else 'lifecycle_capture_ready' if require_lifecycle else 'lineage_capture_ready','pid':key[0],'verified_semantics':False}),flush=True)
                    except (OSError,ValueError,RuntimeError) as exc:
                        previous=raw.get('native_host',{}) if require_effects else {}
                        raw['native_host']=dict(previous,status='unavailable',reason=str(exc))
                    if require_lineage and raw['native_host'].get('status')=='unavailable':raise RuntimeError(raw['native_host']['reason'])
                    if require_effects and not window_ready and time.monotonic()-start>=3:
                        raise RuntimeError('effect_window_not_ready:scheduler_actor_or_hp_unavailable')
                    snapshot=output/(f"sample-{count:04d}.json");snapshot.write_text(canonical(raw),encoding="utf-8")
                    packet=raw['native_host'].get('lineage_results',{})
                    if packet.get('status')=='raw-evidence':
                        last_lineage={'key':key,'process':dict(raw['process']),'origin':raw.get('origin','game'),'packet':packet}
                        lineage_gaps.extend(packet['missing_sequence_ranges'])
                    entry={"elapsed_ms":int((time.monotonic()-start)*1000),"sample":snapshot.name,"origin":raw.get('origin','game'),"verified_semantics":False}
                except (OSError,ValueError,RuntimeError) as exc:
                    sampling_error=str(exc);invalidate_window(sampling_error)
                    if require_effects and isinstance(raw,dict) and raw.get('native_host',{}).get('effect_results'):
                        (output/'effect-failed-sample.json').write_text(canonical(raw),encoding='utf-8')
                    entry={"elapsed_ms":int((time.monotonic()-start)*1000),"status":"unavailable","reason":str(exc)}
                stream.write(canonical(entry)+"\n");stream.flush();count+=1
                if entry.get("status")=="unavailable":break  # no repeated request to start a game
                time.sleep(.5)
            if last_lineage:
                previous=last_lineage['packet'];mode=previous.get('capture') or {}
                stopped=mode.get('installed')==0 and mode.get('tracking')==0
                if not (stopped and previous.get('read_complete')):
                    cursor=previous['next_sequence']
                    try:
                        native=capture_host(last_lineage['process'],after_lineage=cursor,lineage_only=True)
                        tail=native['lineage_results']
                        if tail.get('capture') is None:
                            known=(previous.get('capture') or {}).get('last_sequence',cursor)
                            tail['last_observed_capture']=previous.get('capture')
                            if known>tail['next_sequence']:tail['unread_sequence_ranges']=[[tail['next_sequence']+1,known]]
                    except (OSError,ValueError,RuntimeError) as exc:
                        last=(previous.get('capture') or {}).get('last_sequence',cursor)
                        tail={'status':'unavailable','records':[],'after_sequence':cursor,'next_sequence':cursor,
                              'missing_sequence_ranges':[],'unread_sequence_ranges':[[cursor+1,last]] if last>cursor else [[cursor+1,None]],
                              'read_complete':False,'tail_end_unknown':True,'reason':str(exc),'verified_semantics':False,'capture':previous.get('capture')}
                        native={'status':'unavailable','reason':str(exc),'lineage_results':tail}
                    raw={'process':last_lineage['process'],'origin':last_lineage['origin'],'kind':'native-tail','game_applied':False,'native_host':native}
                    snapshot=output/(f"sample-{count:04d}.json");snapshot.write_text(canonical(raw),encoding='utf-8')
                    stream.write(canonical({'elapsed_ms':int((time.monotonic()-start)*1000),'sample':snapshot.name,'phase':'tail',
                                            'origin':last_lineage['origin'],'lineage_read_complete':tail['read_complete'],'verified_semantics':False})+'\n');stream.flush();count+=1
                    last_lineage['packet']=tail;lineage_gaps.extend(tail['missing_sequence_ranges'])
                    mode=tail.get('capture') or {}
                    if mode.get('tracking')==0:lineage_stopped=True
            if last_effect:
                # Drain the original pipe generation without re-enumerating a
                # process or requiring an actor to remain spawned.
                previous=last_effect['packet'];cursor=previous['next_sequence']
                try:
                    native=capture_host(last_effect['process'],after_effect=cursor,effects_only=True)
                    tail=native['effect_results']
                    if (tail.get('capture') or {}).get('epoch')!=previous['capture']['epoch']:
                        tail.update(read_complete=False,tail_end_unknown=True,reason='effect_capture_epoch_changed')
                except (OSError,ValueError,RuntimeError) as exc:
                    tail={'status':'unavailable','records':[],'after_sequence':cursor,'next_sequence':cursor,
                          'missing_sequence_ranges':[],'unread_sequence_ranges':[[cursor+1,None]],'read_complete':False,
                          'tail_end_unknown':True,'reason':str(exc),'verified_semantics':False}
                    native={'status':'unavailable','reason':str(exc)}
                context={k:native[k] for k in ('bootstrap','native_actor_source','native_equipment_source','native_marker_source','native_production_status','read_uptime_ms','status','reason') if k in native}
                (output/'effect-tail.json').write_text(canonical({'process':last_effect['process'],'effect_results':tail,'native_host':context,'game_applied':False}),encoding='utf-8')
                if window_ready:
                    identity,usable=_window_observation(native,tail)
                    if not tail.get('read_complete') or not usable or identity!=window_actor:
                        invalidate_window(tail.get('reason','final_scheduler_actor_or_hp_unavailable'))
                stream.write(canonical({'phase':'effect-tail','sample':'effect-tail.json','effect_read_complete':tail['read_complete'],'verified_semantics':False})+'\n');stream.flush()
                last_effect['packet']=tail;effect_gaps.extend(tail['missing_sequence_ranges'])
    finally:
        if child:
            child.terminate()
            try:child.wait(3)
            except subprocess.TimeoutExpired:child.kill();child.wait(3)
            child.stdout.close()
    result={"directory":str(output.resolve()),"samples":count,"game_applied":False,"verified_semantics":False}
    if require_effects:result.update(effect_window_was_ready=window_was_ready,effect_window_ready=window_ready,effect_observation_window_complete=False,full_history=False)
    if entry.get('status')=='unavailable':result.update(status='unavailable',reason=entry['reason'])
    else:result['status']='recorded_with_capture_stopped' if lineage_stopped else 'recorded'
    if last_lineage:
        final=last_lineage['packet'];complete=final.get('read_complete',False) and not lineage_gaps and sampling_error is None
        result.update(lineage_read_complete=complete,lineage_unread_sequence_ranges=final.get('unread_sequence_ranges',[]),
                      lineage_missing_sequence_ranges=lineage_gaps,lineage_tail_end_unknown=final.get('tail_end_unknown',False),lineage_process=last_lineage['process'])
        if not complete:
            result['status']='recorded_incomplete'
            result['reason']=sampling_error or final.get('reason','lineage_records_missing')
    if last_effect:
        final=last_effect['packet'];complete=final.get('read_complete',False) and not effect_gaps and sampling_error is None
        result.update(effect_read_complete=complete,effect_missing_sequence_ranges=effect_gaps,effect_missing_prefix=effect_prefix,
                      effect_unread_sequence_ranges=final.get('unread_sequence_ranges',[]),effect_tail_end_unknown=final.get('tail_end_unknown',False))
        if require_effects:result.update(effect_observation_window_complete=complete and window_ready,effect_window_ready=window_ready,full_history=False)
        if not complete:result.update(status='recorded_incomplete',reason=sampling_error or final.get('reason','effect_records_missing'))
    if require_effects and not window_ready and result.get('status')=='recorded':result.update(status='recorded_without_ready_window',reason='effect_window_not_ready:scheduler_actor_or_hp_unavailable')
    if window_invalidated:result.update(status='recorded_incomplete',reason=window_invalidated,effect_window_invalidated_reason=window_invalidated)
    return result


def main(argv=None):
    """Probe-only entry; portable copies need no rules or general CLI modules."""
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--seconds",type=int,default=180)
    parser.add_argument("--collector",type=Path)
    parser.add_argument("--actor",type=lambda text:int(text,0))
    parser.add_argument('--invocations',action='store_true',help='read raw entry and paired return evidence from a compatible already-loaded host; never install a hook')
    parser.add_argument('--require-lineage',action='store_true',help='stop before operations unless the fixed lineage hooks are actually installed and tracking')
    parser.add_argument('--require-lifecycle',action='store_true',help='require actual enabled seven-site lifecycle source, current process and usable ME3 launch origin before operations')
    parser.add_argument('--require-effects',action='store_true',help='require the actual active eleven-site read-only effect source before operations')
    args=parser.parse_args(argv)
    print(canonical(record(args.output,seconds=args.seconds,collector=args.collector,actor=args.actor,invocations=args.invocations or args.require_lineage,require_lineage=args.require_lineage,require_lifecycle=args.require_lifecycle,require_effects=args.require_effects)))


if __name__=="__main__":main()
