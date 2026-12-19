"""Explicit owned-marker test windows in an already pinned combat scope.

This is a bounded validation source, separate from native semantic readiness.
The old positive observation is a boundary, never retroactive kill credit.
"""
import json
from .backend import Stale,Unavailable
from .protocol import canonical,Rejected


def validate_plan(plan):
    if not isinstance(plan,dict):raise Rejected('sandbox_marker_test_plan_invalid')
    single=(plan.get('version')==1 and plan.get('purpose')=='single-next-owned-marker-candidate' and plan.get('candidate_limit')==1)
    continuous=(plan.get('version')==2 and plan.get('purpose')=='same-scope-continuous-owned-marker-candidates' and
        'candidate_limit' in plan and plan['candidate_limit'] is None)
    if (not (single or continuous) or
        (plan.get('listener'),plan.get('pulse'))!=(9600187,9600188) or
        type(plan.get('start_after_sequence')) is not int or plan['start_after_sequence']<0 or
        type(plan.get('baseline_call_id')) is not int or
        (plan['baseline_call_id']<=0 if plan['start_after_sequence'] else plan['baseline_call_id']!=0) or
        not isinstance(plan.get('held_item'),str) or not plan['held_item'].startswith('item:')):
        raise Rejected('sandbox_marker_test_plan_invalid')
    return plan


def admission(runtime,packet,*,durable=False):
    ingress=runtime.native_run;proof=getattr(ingress,'proof',{})
    plan=proof.get('marker_credit_test')
    if plan is None:return None
    validate_plan(plan);scope=ingress.scope or {}
    if (scope.get('semantics')!='sandbox-test' or getattr(runtime.rules,'EQUIPMENT_PRESENCE_VERSION',0)!=1 or
        (packet.get('process_started'),packet.get('actor_epoch'))!=(proof['process_started'],proof['actor_binding']['epoch']) or
        runtime.account!='account:steam:'+str(proof['entry']['steam_id']) or
        (packet.get('listener'),packet.get('pulse'))!=(plan['listener'],plan['pulse']) or
        not packet.get('enabled') or not packet.get('listener_ready') or not packet.get('current_valid') or packet.get('lost')):
        raise Unavailable('sandbox_marker_test_current_scope_unavailable')
    if not durable:return plan
    run=runtime.ingress.run;prefix='native-marker:'+run+':'+str(packet['process_started'])+':'+str(packet['actor_epoch'])+':'
    if plan['start_after_sequence']:
        row=runtime.store.db.execute('SELECT body FROM meta WHERE key=?',(prefix+'event:'+str(plan['start_after_sequence']),)).fetchone()
        if not row:raise Unavailable('sandbox_marker_test_baseline_not_archived')
        event=json.loads(row[0])
        if (event.get('call_id')!=plan['baseline_call_id'] or event.get('kind')!=22 or event.get('state')!=1 or
            event.get('actor_epoch')!=packet['actor_epoch'] or event.get('steam_id')!=proof['entry']['steam_id'] or
            not event.get('equipment_valid')):raise Stale('sandbox_marker_test_baseline_changed')
    key=prefix+('sandbox-continuous-plan' if plan['version']==2 else 'sandbox-test-plan');body=canonical(plan)
    previous=runtime.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
    if not previous and packet['last_sequence']!=plan['start_after_sequence']:
        raise Unavailable('sandbox_marker_test_new_candidates_precede_activation')
    if not previous and plan['version']==2:
        frame=packet.get('current_equipment') or {};items=packet.get('current_items') or []
        selected=frame.get('selected_slots') or []
        if (len(items)!=6 or len(selected)!=2 or any(type(i) is not int or not 0<=i<6 for i in selected) or
            not any('item:'+str(items[i].get('domain_uuid'))==plan['held_item'] and
                items[i].get('domain_key') and items[i].get('domain_revision') for i in selected)):
            raise Unavailable('sandbox_marker_continuous_activation_target_not_held')
    runtime.store.db.execute('INSERT OR IGNORE INTO meta VALUES(?,?)',(key,body))
    if runtime.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()[0]!=body:
        raise Stale('sandbox_marker_test_plan_changed')
    return plan
