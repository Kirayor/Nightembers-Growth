"""Prepare a loadable ME3 native host; never alter a profile or start a game."""
import json
import shutil
import struct
from pathlib import Path

from .protocol import ROOT,canonical


def stage(output,*,phase_probe=False,inventory_results=False,capture_seconds=600,lineage_results=False,creation_receipts=False,lifecycle_results=False,continuous_events=False,effect_results=False,native_handoff_revision=None,production_policy=None,marker_policy=None,feedback_policy=None,general_policy=None,ordinary_policy=None):
    build=ROOT/"runtime-adapter/build";output=Path(output).resolve()
    if output.exists():raise ValueError("host stage requires a new directory")
    if native_handoff_revision is not None and (not isinstance(native_handoff_revision,str) or not native_handoff_revision.strip()):raise ValueError('native_handoff_revision must be a nonempty string')
    if production_policy is not None:
        if len(production_policy[0])!=12344:raise ValueError('production policy ABI mismatch')
        continuous_events=effect_results=creation_receipts=True
    if marker_policy is not None and (production_policy is None or len(marker_policy[0])!=2080):raise ValueError('marker host requires the explicit production and marker policies')
    if feedback_policy is not None and (marker_policy is None or len(feedback_policy[0])!=1072):raise ValueError('feedback requires marker host and exact C policy')
    if general_policy is not None and (feedback_policy is None or len(general_policy[0])!=200096):raise ValueError('general effects require feedback host and exact C execution policy')
    if ordinary_policy is not None and (general_policy is None or len(ordinary_policy[0])!=559648):raise ValueError('native ordinary requires the general host and exact C original-row policy')
    if continuous_events:phase_probe=inventory_results=lineage_results=lifecycle_results=True
    if effect_results:phase_probe=inventory_results=lineage_results=lifecycle_results=True
    if type(capture_seconds) is not int or not 1<=capture_seconds<=900:raise ValueError('capture_seconds must be 1..900')
    if creation_receipts and not (phase_probe and lineage_results):raise ValueError('creation receipts require explicit lineage capture and native phase registration')
    if lifecycle_results and not lineage_results:raise ValueError('lifecycle capture requires explicit lineage capture')
    native=build/"nightembers_runtime_gate.dll"
    route=(build/"native-profile.bin").read_bytes();scheduler=(build/"scheduler-profile.bin").read_bytes()
    if len(route)!=96 or len(scheduler)!=64:raise ValueError("native bootstrap profile layout mismatch")
    if not native.is_file():raise ValueError("build native host first")
    if inventory_results and len((build/'capture-profile.bin').read_bytes())!=64:raise ValueError('paired capture profile layout mismatch')
    if lineage_results:
        if not inventory_results:raise ValueError('lineage capture requires explicit inventory_results')
        lineage=(build/'lineage-profile.bin').read_bytes()
        if len(lineage)!=512 or struct.unpack_from('<2I',lineage)!=(0x4e524c47,1):raise ValueError('lineage profile layout mismatch')
        sources=['runtime-adapter/night_runtime/'+name+'.py' for name in ('__init__','protocol','backend','native_pipe','host_probe','concentrated_probe','lineage_analysis')]
        sources+=['reinforcement-flow/'+name+'.py' for name in ('process_reader','native_item_layout','item_effect_cache','capture_runtime')]
        if lifecycle_results:sources.append('runtime-adapter/night_runtime/launch_origin.py')
        if effect_results:sources.append('runtime-adapter/night_runtime/effect_evidence.py')
        if any(not (ROOT/source).is_file() for source in sources):raise ValueError('lineage recorder sources missing')
    if lifecycle_results:
        lifecycle=(build/'lifecycle-profile.bin').read_bytes()
        if len(lifecycle)!=704 or struct.unpack_from('<2I',lifecycle)!=(0x4e524c47,2):raise ValueError('lifecycle profile layout mismatch')
    if effect_results:
        effect=(build/'effect-profile.bin').read_bytes()
        if len(effect)!=1088 or struct.unpack_from('<2I',effect)!=(0x4e524c47,3):raise ValueError('effect profile layout mismatch')
    output.mkdir(parents=True)
    shutil.copy2(native,output/native.name)
    config=struct.pack("<4I",0x4e524253,8 if ordinary_policy is not None else 7 if general_policy is not None else 6 if feedback_policy is not None else 5 if marker_policy is not None else 4 if production_policy is not None else 3 if effect_results else 2 if continuous_events else 1,int(phase_probe),0xffffffff if continuous_events else capture_seconds if inventory_results else 0)+route+scheduler
    (output/"bootstrap.bin").write_bytes(config)
    if production_policy is not None:
        (output/'production-profile.bin').write_bytes(production_policy[0])
        (output/'production-profile.json').write_text(canonical(production_policy[1]),encoding='utf-8')
    if marker_policy is not None:
        (output/'kill-marker-profile.bin').write_bytes(marker_policy[0])
        (output/'kill-marker-profile.json').write_text(canonical(marker_policy[1]),encoding='utf-8')
        for name in ('kill-marker-capture-profile.bin','kill-marker-capture-profile.json'):shutil.copy2(build/name,output/name)
    if feedback_policy is not None:
        (output/'growth-feedback-profile.bin').write_bytes(feedback_policy[0])
        (output/'growth-feedback-profile.json').write_text(canonical(feedback_policy[1]),encoding='utf-8')
    if general_policy is not None:
        (output/'general-effects-profile.bin').write_bytes(general_policy[0])
        (output/'general-effects-profile.json').write_text(canonical(general_policy[1]),encoding='utf-8')
    if ordinary_policy is not None:
        (output/'native-ordinary-profile.bin').write_bytes(ordinary_policy[0])
        (output/'native-ordinary-profile.json').write_text(canonical(ordinary_policy[1]),encoding='utf-8')
    for name in ("native-profile.json","scheduler-profile.json"):
        shutil.copy2(build/name,output/name)
    if inventory_results:
        for name in ('capture-profile.bin','capture-profile.json'):shutil.copy2(build/name,output/name)
    if lineage_results:
        for name in ('lineage-profile.bin','lineage-profile.json'):shutil.copy2(build/name,output/name)
        if lifecycle_results:
            for name in ('lifecycle-profile.bin','lifecycle-profile.json'):shutil.copy2(build/name,output/name)
        if effect_results:
            for name in ('effect-profile.bin','effect-profile.json'):shutil.copy2(build/name,output/name)
        for source in sources:
            target=output/'app'/source;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/source,target)
        launcher='''from pathlib import Path
import argparse,sys
root=Path(__file__).resolve().parent
sys.path.insert(0,str(root/'app/runtime-adapter'))
from night_runtime.protocol import canonical
from night_runtime import concentrated_probe,lineage_analysis
parser=argparse.ArgumentParser(description='Read an already-loaded native lineage host; never install or start a game.')
parser.add_argument('--diagnose',action='store_true')
parser.add_argument('--output',type=Path)
parser.add_argument('--seconds',type=int,default=180)
args=parser.parse_args()
if args.diagnose:
    print(canonical({'status':'offline_ok','sources':11,'capture_enabled':False,'gameplay_ready':False}))
else:
    if args.output is None:parser.error('--output is required for capture')
    result=concentrated_probe.record(args.output,seconds=args.seconds,invocations=True,require_lineage=True)
    summary=lineage_analysis.summarize(args.output)
    (args.output/'lineage-summary.json').write_text(canonical(summary),encoding='utf-8')
    print(canonical(dict(result,lineage_records=summary['record_count'],summary=str((args.output/'lineage-summary.json').resolve()),verified_semantics=False)))
'''
        if production_policy is not None:
            launcher=launcher.replace("'gameplay_ready':False}","'gameplay_ready':False,'production_candidate':True,'game_effects_enabled_by_profile':True}")
        if marker_policy is not None:
            launcher=launcher.replace("'game_effects_enabled_by_profile':True}","'game_effects_enabled_by_profile':True,'kill_marker_observation':True,'marker_semantic_ready':False}")
        (output/'capture.py').write_text(launcher,encoding='utf-8')
        if lifecycle_results:
            launcher=launcher.replace('require_lineage=True)','require_lineage=True,require_lifecycle=True)')
            launcher=launcher.replace("'sources':11", "'sources':"+str(len(sources)))
            (output/'capture.py').write_text(launcher,encoding='utf-8')
        if effect_results:
            launcher=launcher.replace('require_lifecycle=True)','require_lifecycle=True,require_effects=True)')
            launcher=launcher.replace('    summary=lineage_analysis.summarize(args.output)',"    from night_runtime.effect_evidence import summarize as summarize_effects\n    (args.output/'effect-summary.json').write_text(canonical(summarize_effects(args.output)),encoding='utf-8')\n    summary=lineage_analysis.summarize(args.output)")
            (output/'capture.py').write_text(launcher,encoding='utf-8')
    fragment='[[natives]]\npath = '+json.dumps((output/native.name).as_posix())+'\nload_early = false\n'
    (output/"me3-native-fragment.toml").write_text(fragment,encoding="utf-8")
    result={"status":"staged-not-installed","phase_probe":phase_probe,'inventory_results':inventory_results,'capture_seconds':capture_seconds if inventory_results else 0,"game_effects_enabled":False,"directory":str(output),
            "entry":"DllMain -> worker -> validated profile -> local pipe -> optional paired capture with own-process quiescence -> optional native phase registration",
            "registration_evidence":"static candidate; repeated real callbacks still required"}
    result['lineage_results']=lineage_results
    result.update(lifecycle_results=lifecycle_results,lifecycle_origin_rpc=20,lifecycle_source_rpc=21,actor_source_rpc=22,
                  capture_lifetime='bounded-sampling-window; not a full-run production event source',
                  source_limits={'seconds':capture_seconds if inventory_results else 0,'creation_items':4096,'creation_history':256,'lifecycle_history':64})
    result.update(creation_receipts=creation_receipts,runtime_semantic_events_enabled=False,gameplay_ready=False,
                  startup_stack_fix='v7-static-DllMain-path',startup_log='nightembers-runtime-startup.log')
    if creation_receipts:result.update(creation_receipts_rpc=17,domain_key_agreement_rpc=18,
        semantic_authority='unavailable-session-account-quality-and-admitted-actor-provider',
        phase_admission='independent in-process scheduler and host admission required; never automatic',
        attachment_binding='unavailable-without-actual-proxy-and-refresh-provider')
    if lineage_results:result.update(lineage_record_bytes=2416,lineage_page_header_bytes=40,lineage_results_rpc=16,lineage_profile_bytes=512,
                                    capture_entry='python capture.py --output <new-directory> --seconds 180',capture_diagnose='python capture.py --diagnose',recorder_sources=sources)
    if lifecycle_results:result.update(lineage_profile_bytes=704,lineage_sites=7,
        require_lifecycle=True,capture_ready_status='lifecycle_capture_ready',
        actual_boundary_source='C27870 mode-reset acceptance and 1FED40 successful saved GameData load from 6B255D',
        semantic_authority='actual account/save/run sources connected; affix/capability metadata and admitted actor/proxy producer still required',
        continuation_scope='normal mod-managed reload of registered active account/save; manual replacement, rollback and out-of-mod play unsupported')
    if continuous_events:
        result.update(continuous_events=True,bootstrap_abi=2,capture_seconds=None,
            capture_lifetime='until explicit stop or process exit; no sampling deadline',
            event_source='seven fixed sites plus observed read-only phase; mutation admission remains independent')
        result['source_limits']['seconds']=None
    if effect_results:result.update(effect_results=True,bootstrap_abi=3,lineage_profile_bytes=1088,lineage_sites=11,
        effect_trace_rpc=26,item_object_status_rpc=27,effect_record_bytes=304,effect_page_bytes=2496,
        require_effects=True,capture_ready_status='effect_window_ready',trace_ready_status='effect_capture_ready',
        effect_window_ready_status='effect_window_ready',effect_bulk_trace_rpc=28,effect_bulk_page=256,effect_bulk_max_bytes=77888,effect_history=65536,
        scheduler_diagnostic_rpc=29,effect_window_origin='fresh local high-water mark; old prefix retained as missing history',
        event_source='eleven fixed sites; actual local actor apply/PARAM lookup/HP aggregate/physical node getter; read-only',
        result_limits='getter returns and observed HP are raw evidence; final damage and mutation admission remain separate')
    if production_policy is not None:
        result.update(bootstrap_abi=4,game_effects_enabled=True,production_candidate=True,
            entry='DllMain -> ABI4 policy -> actual observed phase -> native production caller -> verified item/actor providers -> solo.py/B intents -> native postflight',
            phase_admission='concrete in-process checks; RPC31 agrees actor journal key only, never pointers or proof flags',
            production_status_rpc=30,actor_journal_agreement_rpc=31,
            execution_scope=production_policy[1]['execution_scope'],attachment_binding='listener-free identity cache plus trusted creation-table commit',
            scalar_effects=['positive.03','ordinary.hp'],kill_credit_source='unavailable',
            semantic_authority='real acquisition/reinforcement receipts and sole B decisions; no kill event without actual credit source',
            native_rows='finite immutable retained arena; refuses at capacity; no published row reuse',
            result_limits='offline executable candidate; actual game acquisition/upgrade/cache refresh/getter consumption still need one focused acceptance')
    if marker_policy is not None:
        result.update(bootstrap_abi=5,kill_marker_observation=True,marker_source_rpc=32,marker_consumption_ack_rpc=33,
            lineage_sites=12,lineage_profile_bytes=1184,
            event_source='twelve pinned sites; common apply-return kind22 and event-time six slots; candidate trigger semantics unverified',
            kill_credit_source='candidate-observation-only',marker_semantic_ready=False,
            marker_resources={'listener':marker_policy[1]['listener'],'pulse':marker_policy[1]['pulse']},
            entry='ABI5 production host plus one owned neutral trigger; actual apply-return receipts retained independently of getter trace',
            result_limits=marker_policy[1]['required_live_semantic'])
    if feedback_policy is not None:result.update(bootstrap_abi=6,growth_feedback=True,feedback_request_rpc=35,feedback_poll_rpc=36,
        feedback_profile_bytes=1072,feedback_request_bytes=72,feedback_receipt_bytes=48,
        feedback_pulse=feedback_policy[1]['pulse'],feedback_result='at-most-once phase invocation; rendered VFX unverified')
    if general_policy is not None:result.update(bootstrap_abi=7,general_effects=True,general_effect_status_rpc=37,
        general_effect_profile_bytes=200096,actual_supported_keys=sorted(general_policy[1]['resources']),
        execution_scope='C finite parameter rows and numeric masks; five attack getters and HP/FP/stamina caches; other field consumption and action conditions unverified',
        result_limits='parameter executor availability does not provide missing game events, attribute baseline or final combat validation')
    if ordinary_policy is not None:result.update(bootstrap_abi=8,native_ordinary=True,native_ordinary_status_rpc=38,
        native_ordinary_profile_bytes=559648,native_ordinary_supported_keys=ordinary_policy[1]['actual_supported_keys'],
        native_ordinary_scope='per-item original ordinary slot1; actual engine cache and controller dispatch; native conditions preserved; foreign same-ID conflicts refused')
    if native_handoff_revision is not None:result['native_handoff_revision']=native_handoff_revision
    (output/"host-stage.json").write_text(canonical(result),encoding="utf-8")
    return result


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--phase-probe',action='store_true');parser.add_argument('--inventory-results',action='store_true')
    parser.add_argument('--lineage-results',action='store_true');parser.add_argument('--capture-seconds',type=int,default=600)
    parser.add_argument('--lifecycle-results',action='store_true')
    parser.add_argument('--continuous-events',action='store_true')
    parser.add_argument('--effect-results',action='store_true')
    parser.add_argument('--native-handoff-revision')
    args=parser.parse_args();print(canonical(stage(args.output,phase_probe=args.phase_probe,inventory_results=args.inventory_results,
                                                 lineage_results=args.lineage_results,lifecycle_results=args.lifecycle_results,continuous_events=args.continuous_events,effect_results=args.effect_results,capture_seconds=args.capture_seconds,native_handoff_revision=args.native_handoff_revision)))
