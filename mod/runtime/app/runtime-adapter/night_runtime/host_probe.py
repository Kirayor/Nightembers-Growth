"""Observe an already-loaded host; never load a DLL or start a game."""
from .native_pipe import PipeClient


def _effect_snapshot(client,after):
    """Drain one observed high-water mark, or declare a fresh local window."""
    records=[];cursor=after;gaps=[];target=None;capture=None;error=None;scope=None
    bulk=getattr(client,'effect_trace_bulk',None);reader=bulk or client.effect_trace;capacity=256 if bulk else 8
    try:
        if after is None:
            page=reader(0xffffffffffffffff);start=page['last_sequence'];capture={k:v for k,v in page.items() if k!='records'}
            return {'status':'raw-evidence','records':[],'after_sequence':start,'next_sequence':start,'missing_sequence_ranges':[],
                'missing_prefix':[1,start] if start else None,'unread_sequence_ranges':[],'drain_target_sequence':start,
                'observation_start_sequence':start,'read_complete':True,'tail_end_unknown':False,'verified_semantics':False,
                'capture':capture,'read_mode':'bulk' if bulk else 'legacy','page_capacity':capacity}
        for _ in range(256 if bulk else 128):
            page=reader(cursor)
            current=(page['epoch'],page['process_started'])
            if scope is None:
                scope=current;target=page['last_sequence'];capture={k:v for k,v in page.items() if k!='records'}
                # A newly attached recorder can start at the retained prefix.
                # Report its missing history separately from a mid-read gap.
                if after==0:cursor=page['first_sequence']-1
            elif current!=scope:raise ValueError('effect_capture_scope_changed')
            else:
                capture['active']=page['active'];capture['lost']=max(capture['lost'],page['lost'])
            for value in page['records']:
                if value['sequence']>target:break
                if value['sequence']<=cursor:raise ValueError('effect_capture_sequence_invalid')
                if value['sequence']>cursor+1:gaps.append([cursor+1,value['sequence']-1])
                cursor=value['sequence'];records.append(value)
            if cursor>=target:break
            if not page['records']:raise ValueError('effect_capture_page_missing')
        if target is not None and cursor<target:error='effect_capture_page_budget'
    except (OSError,ValueError,RuntimeError,AttributeError) as exc:error=str(exc)
    if cursor is None:cursor=0
    unread=[[cursor+1,target]] if target is not None and target>cursor else ([[cursor+1,None]] if error else [])
    result={'status':'raw-evidence' if capture is not None else 'unavailable','records':records,
            'after_sequence':after,'next_sequence':cursor,'missing_sequence_ranges':gaps,
            'missing_prefix':[1,capture['first_sequence']-1] if after==0 and capture and capture['first_sequence']>1 else None,
            'unread_sequence_ranges':unread,'drain_target_sequence':target,'capture':capture,
            'read_complete':target is not None and cursor>=target and not gaps and not error,
            'tail_end_unknown':bool(error),'verified_semantics':False}
    result.update(read_mode='bulk' if bulk else 'legacy',page_capacity=capacity)
    if error:result['reason']=error
    return result


def _require_effects(info,result):
    packet=result.get('effect_results') or {};source=packet.get('capture') or {}
    if source.get('active')!=1:raise ValueError('effect_capture_not_ready:eleven_site_effect_host_required')
    if source.get('process_started')!=info['process_started'] or not source.get('epoch'):
        raise ValueError('effect_capture_not_ready:source_process_or_epoch_mismatch')
    if source.get('lost') or packet.get('read_complete') is not True:
        raise ValueError('effect_capture_not_ready:source_lost_or_unread')
    if packet.get('read_mode')!='bulk' or packet.get('page_capacity',0)<256:
        raise ValueError('effect_capture_not_ready:bulk_reader_required_for_window')


def _lineage_snapshot(client,after):
    """Read through one observed high-water mark, never chase a live producer."""
    records=[];cursor=after;gaps=[];target=None;capture=None;error=None
    try:
        for _ in range(32):  # native ring=1024, page=32
            page=client.lineage_results(cursor)
            observed=getattr(client,'lineage_capture_status',None)
            if observed is not None:capture=dict(observed)
            if target is None and capture is not None:target=capture['last_sequence']
            for value in page:
                if value['sequence']>cursor+1:gaps.append([cursor+1,value['sequence']-1])
                cursor=value['sequence'];records.append(value)
            if target is not None and cursor>=target:break
            if len(page)<32:
                error='lineage_tail_not_available';break
    except (OSError,ValueError,RuntimeError) as exc:error=str(exc)
    last=(capture or {}).get('last_sequence',cursor)
    unread=[[cursor+1,last]] if last>cursor else ([[cursor+1,None]] if error else [])
    complete=target is not None and cursor>=target and not unread and not error and not gaps
    result={'status':'raw-evidence' if capture is not None or records else 'unavailable','records':records,
            'after_sequence':after,'next_sequence':cursor,'missing_sequence_ranges':gaps,
            'unread_sequence_ranges':unread,'drain_target_sequence':target,'read_complete':complete,
            'tail_end_unknown':bool(error),'verified_semantics':False,'capture':capture}
    if error:result['reason']=error
    elif unread:result['reason']='lineage_page_budget_or_producer_advanced'
    return result


def _require_lifecycle(info,result):
    source=result.get('native_lifecycle_source') or {}
    if source.get('status')=='unavailable' or not source:
        raise ValueError('lifecycle_capture_not_ready:RPC21_unavailable:'+str(source.get('reason','seven_site_lifecycle_host_required')))
    if source.get('source_enabled')!=1 or source.get('tracking')!=1:
        raise ValueError('lifecycle_capture_not_ready:seven_site_source_not_enabled_or_tracking')
    if source.get('process_started')!=info['process_started'] or not source.get('epoch'):
        raise ValueError('lifecycle_capture_not_ready:source_process_or_epoch_mismatch')
    if source.get('source_lost') or source.get('read_complete') is not True:
        raise ValueError('lifecycle_capture_not_ready:source_lost_or_unread')
    origin=result.get('native_launch_origin') or {}
    # Reuse the runtime's actual initializer/config/account check. An actor
    # need not exist yet: collecting from the title/lobby must remain possible.
    from .launch_origin import save_namespace
    try:save_namespace(origin,info['process_started'],source.get('steam_id'))
    except (KeyError,TypeError,ValueError,RuntimeError) as exc:
        raise ValueError('lifecycle_capture_not_ready:launch_origin_unavailable:'+str(exc)) from None
    actor=result.get('native_actor_source') or {}
    if type(actor.get('status')) is not int or actor['status'] not in (0,1) or actor.get('profile_valid')!=1:
        raise ValueError('lifecycle_capture_not_ready:RPC22_unavailable_or_profile_mismatch:'+str(actor.get('reason','actor_source_unsupported')))


def _marker_observation(client,info,result):
    """Observe queue watermarks only; solo owns durable receipts and ACKs."""
    reader=getattr(client,'marker_packet',None)
    if reader is None:return
    try:
        packet=reader(0xffffffffffffffff)
        result['native_marker_source']=dict(packet,status='raw-evidence' if packet.get('enabled') else 'disabled',
            receipt_archive='solo state/bridge.sqlite meta native-marker:*:event:*; this observer never ACKs')
        if packet.get('enabled') and packet.get('process_started')!=info['process_started']:
            result['native_marker_source'].update(status='unavailable',reason='native_marker_source_process_changed')
    except (OSError,ValueError,RuntimeError) as exc:
        result['native_marker_source']={'status':'unavailable','reason':str(exc)}
    if result['native_marker_source'].get('enabled'):
        reader=getattr(client,'production_status',None)
        try:result['native_production_status']=reader() if reader else {'status':'unavailable'}
        except (OSError,ValueError,RuntimeError) as exc:result['native_production_status']={'status':'unavailable','reason':str(exc)}


def _refresh_window_observation(client,info,result):
    # Large effect/lineage drains can outlive a freshness interval. Read the
    # current gate together after the drain, using the same unchanged gate.
    _marker_observation(client,info,result)
    bootstrap=client.bootstrap()
    if bootstrap['process_started'] not in (0,info['process_started']):raise ValueError('resident_process_generation_changed')
    result['bootstrap']=bootstrap
    for method,key in (('actor_source','native_actor_source'),('equipment_source','native_equipment_source')):
        reader=getattr(client,method,None)
        try:result[key]=reader() if reader else {'status':'unavailable'}
        except (OSError,ValueError,RuntimeError) as exc:result[key]={'status':'unavailable','reason':str(exc)}


def capture_host(info,*,actor_keys=(),invocations=False,after_result=0,after_lineage=0,lineage_only=False,require_lifecycle=False,
                 after_effect=0,effects_only=False,require_effects=False):
    name="\\\\.\\pipe\\Nightembers-"+str(info["pid"])+"-"+str(info["process_started"])
    client=PipeClient(name,expected_server_pid=info["pid"],timeout_ms=500)
    try:
        bootstrap=client.bootstrap()
        if bootstrap["process_started"] not in (0,info["process_started"]):raise ValueError("resident_process_generation_changed")
        if effects_only:
            result={'pipe':name,'bootstrap':bootstrap,'effect_results':_effect_snapshot(client,after_effect)}
            _refresh_window_observation(client,info,result)
            clock=getattr(client,'uptime_ms',None)
            if clock:result['read_uptime_ms']=clock()
            return result
        if lineage_only:return {'pipe':name,'bootstrap':bootstrap,'lineage_results':_lineage_snapshot(client,after_lineage)}
        result={"pipe":name,"capabilities":client.info(),"bootstrap":bootstrap,
                "entry_observations":client.observations(),"properties":{str(key):client.properties(key) for key in actor_keys},
                "semantic_events":"unavailable-unverified-native-sites","durable_identity":"unavailable-unverified-native-token-source"}
        if invocations or require_lifecycle or require_effects:
            if require_effects:
                result['effect_results']=_effect_snapshot(client,after_effect)
                diagnostic=getattr(client,'scheduler_diagnostic',None)
                if diagnostic:
                    try:result['native_scheduler_diagnostic']=diagnostic()
                    except (OSError,ValueError,RuntimeError) as exc:result['native_scheduler_diagnostic']={'status':'unavailable','reason':str(exc)}
                objects=getattr(client,'item_object_status',None)
                try:result['native_item_objects']=objects() if objects else {'status':'unavailable'}
                except (OSError,ValueError,RuntimeError) as exc:result['native_item_objects']={'status':'unavailable','reason':str(exc)}
            for method,key in (('launch_origin','native_launch_origin'),('actor_source','native_actor_source'),
                               ('creation_stream','native_creation_stream'),('equipment_source','native_equipment_source')):
                reader=getattr(client,method,None)
                if reader:
                    try:result[key]=reader()
                    except (OSError,ValueError,RuntimeError) as exc:result[key]={'status':'unavailable','reason':str(exc)}
            items=getattr(client,'current_items',None)
            if items:
                try:
                    first=items();entries=[];page=first;cursor=0
                    for index in range(32):
                        if (page['epoch'],page['process_started'])!=(first['epoch'],first['process_started']):raise ValueError('current_items_capture_scope_changed')
                        entries.extend(page['items']);cursor=page['next_index']
                        if page['done'] or index==31:break
                        page=items(cursor)
                    result['native_current_items']=dict(first,items=entries,next_index=cursor,done=page['done'],read_complete=bool(page['done']))
                except (OSError,ValueError,RuntimeError) as exc:result['native_current_items']={'status':'unavailable','reason':str(exc)}
            lifecycle=getattr(client,'lifecycle_events',None)
            if lifecycle:
                try:
                    first=lifecycle();records=[];cursor=first['first_sequence']-1;last=first['last_sequence']
                    for _ in range(8):
                        page=lifecycle(cursor)
                        if (page['epoch'],page['process_started'])!=(first['epoch'],first['process_started']):raise ValueError('lifecycle_capture_scope_changed')
                        for record in page['events']:
                            if record['sequence']>last:break
                            if record['sequence']!=cursor+1:raise ValueError('lifecycle_capture_sequence_gap')
                            records.append(record);cursor=record['sequence']
                        if cursor>=last:break
                        if not page['events']:raise ValueError('lifecycle_capture_page_missing')
                    result['native_lifecycle_source']=dict(first,events=records,read_complete=cursor>=last,
                        missing_prefix=[1,first['first_sequence']-1] if first['first_sequence']>1 else None)
                except (OSError,ValueError,RuntimeError) as exc:result['native_lifecycle_source']={'status':'unavailable','reason':str(exc)}
            sources=getattr(client,'creation_sources',None)
            if sources:
                try:result['native_provider_sources']=sources()
                except (OSError,ValueError,RuntimeError) as exc:result['native_provider_sources']={'status':'unavailable','reason':str(exc)}
            lineage=getattr(client,'lineage_results',None)
            if lineage:
                result['lineage_results']=_lineage_snapshot(client,after_lineage)
            provider=getattr(client,'inventory_evidence',None)
            try:result['native_inventory_evidence']=provider() if provider else {'status':'unavailable','reason':'resident_inventory_provider_unsupported'}
            except (OSError,ValueError,RuntimeError) as exc:result['native_inventory_evidence']={'status':'unavailable','reason':str(exc)}
            try:result['raw_invocations']=client.invocations()
            except (OSError,ValueError,RuntimeError) as exc:result['raw_invocations']={'status':'unavailable','reason':str(exc)}
            try:
                status=client.capture_status();records=[];cursor=after_result;gaps=[]
                for _ in range(8):
                    page=client.results(cursor)
                    if not page:break
                    for item in page:
                        if item['sequence']>cursor+1:gaps.append([cursor+1,item['sequence']-1])
                        cursor=item['sequence'];records.append(item)
                    if len(page)<128:break
                result['paired_results']={'status':'raw-evidence','capture':client.capture_status(),'records':records,'after_sequence':after_result,'next_sequence':cursor,
                                          'missing_sequence_ranges':gaps,'initial_capture_status':status,'verified_semantics':False}
            except (OSError,ValueError,RuntimeError) as exc:result['paired_results']={'status':'unavailable','reason':str(exc)}
        if require_effects:
            try:_refresh_window_observation(client,info,result)
            except (OSError,ValueError,RuntimeError) as exc:
                return dict(result,bootstrap={'status':'unavailable','reason':str(exc)},status='unavailable',reason=str(exc))
        if require_lifecycle:
            try:_require_lifecycle(info,result)
            except ValueError as exc:
                if require_effects:return dict(result,status='unavailable',reason=str(exc))
                raise
        if require_effects:
            try:_require_effects(info,result)
            except ValueError as exc:result.update(status='unavailable',reason=str(exc))
        clock=getattr(client,'uptime_ms',None)
        if clock:result['read_uptime_ms']=clock()
        return result
    finally:client.close()
