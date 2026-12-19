"""Compare the real team counter through SoloRuntime's existing connection."""
from datetime import datetime,timezone

def sample(runtime,telemetry):
    result=dict(kind='native-grace-counter-observation',captured_at_utc=datetime.now(timezone.utc).isoformat(),
        canonical_events=False,semantic_ready=False,observation_only=True,team_opened=None,scope_match=False,
        limitation='Raw native team statistic, not distinct grace IDs. The approved gameplay consumer uses the scoped team count; gameplay coverage remains untested.')
    client=runtime.backend.client
    if client is None:
        return dict(result,status='unavailable',reason='solo_has_no_current_client',scope=None,native=None)
    native=client.grace_counter();scope=(getattr(getattr(runtime,'native_run',None),'scope',None)or{})
    info=runtime.info or {};confirmed=telemetry.get('status')=='connected' and scope and telemetry.get('run')==scope.get('run_id')
    result['scope']=dict(run=scope.get('run_id'),player=telemetry.get('player'),account=scope.get('account'),
        lifecycle_epoch=scope.get('epoch'),actor_epoch=telemetry.get('actor_epoch'),binding_epoch=telemetry.get('binding_epoch'))if confirmed else None
    if confirmed and native.get('available'):
        expected=(info.get('process_started'),int(scope['account'].split(':')[-1]),telemetry.get('actor_epoch'),scope.get('epoch'))
        result['scope_match']=tuple(native.get(k)for k in ('process_started','steam_id','actor_epoch','provider_epoch'))==expected
    usable=result['scope_match'] and native.get('readable') and native.get('active') and type(native.get('team_opened'))is int
    result.update(native=native,team_opened=native['team_opened']if usable else None,
        status='observation_only'if usable else 'unavailable',reason=None if usable else 'native_counter_or_confirmed_run_scope_unavailable')
    return result
