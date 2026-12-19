"""Prepare durable weapon growth for a shared reducer; never authorize execution.

Source clocks are aligned at the checkpoint; durations and special receipts
continue with their remaining time on the shared clock.
"""
import copy
import json
import uuid


def canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)


def shift_times(value,delta):
    if isinstance(value,list):return [shift_times(v,delta) for v in value]
    if not isinstance(value,dict):return value
    return {k:(v+delta if k in ('time_ms','expires_at_ms','anchor') and type(v) is int else
               shift_times(v,delta)) for k,v in value.items()}


def prepare(core, binding, checkpoints):
    if not core.per_item_growth:raise ValueError('Team bootstrap requires per-item growth')
    namespace=uuid.UUID(binding['run'][4:])
    members={p['account']:p for p in binding['basis']['players']}
    reports={r['source']['account']:r for r in checkpoints}
    if len(reports)!=len(checkpoints) or set(reports)!=set(members) or not 2<=len(members)<=3:
        raise ValueError('Complete distinct team checkpoints required')
    if binding['authority'] not in members:raise ValueError('Team authority is not a member')
    settings=core.db.execute('SELECT data FROM core_settings WHERE id=1').fetchone()[0]
    state=core._empty();state.update(started=True,profile=binding['basis']['profile'],native_growth_scope_version=2,native_growth_seen={})
    state['now_ms']=max(r['state']['now_ms'] for r in checkpoints)
    team=dict(graces=[],grace_history_known=True,rescue_expiries=[],rescue_seen=[],authority=binding['authority'])
    state['teams'][binding['team']]=team
    aliases={};decisions=[];cursors={}
    for account in sorted(members):
        report=reports[account];original=report['state'];player=report['player']
        if (report.get('kind')!='checkpoint' or report.get('run')!=binding['run'] or report.get('team')!=binding['team'] or
            report['source']!=members[account] or report.get('rules_settings')!=settings or
            original.get('profile')!=state['profile'] or original.get('origin') not in ('game','replay') or
            original.get('origin')!=report.get('origin') or not original.get('started') or original.get('ended') or
            set(original.get('players',{}))!={player} or original.get('buffered')):
            raise ValueError('Checkpoint rules, source or active local scope mismatch')
        if state['origin'] is not None and state['origin']!=original['origin']:
            raise ValueError('Cannot mix game and replay checkpoints')
        state['origin']=original['origin']
        source_player=original['players'][player]
        if set(original['teams'])!={source_player['team']}:
            raise ValueError('Checkpoint contains unbound teams')
        source_team=original['teams'][source_player['team']]
        delta=state['now_ms']-original['now_ms']
        shared='player:'+str(uuid.uuid5(namespace,account))
        items={item:'item:'+str(uuid.uuid5(namespace,canonical([account,item]))) for item in original['weapons']}
        mapping={player:shared,**items}
        def mapped(value):
            if isinstance(value,dict):return {mapping.get(k,k):mapped(v) for k,v in value.items()}
            if isinstance(value,list):return [mapped(v) for v in value]
            return mapping.get(value,value) if isinstance(value,str) else value
        member=shift_times(mapped(copy.deepcopy(source_player)),delta)
        member['backlash']={k:t+delta for k,t in member.get('backlash',{}).items()}
        member['team']=binding['team']
        # These are event-time proofs, not durable benefits. The next native
        # growth still needs a new, same-time equipment observation.
        member.pop('native_growth_equipment',None)
        state['players'][shared]=member
        for item,weapon in original['weapons'].items():
            if weapon.get('owner') not in (None,player) or weapon.get('dropped_by') not in (None,player):
                raise ValueError('Checkpoint item belongs to an unbound player')
            if weapon.get('affix') is not None:
                core._validate_import(weapon['affix'],weapon['affix_quality'],weapon['capabilities'])
            state['weapons'][items[item]]=mapped(copy.deepcopy(weapon))
        team['graces']=sorted(set(team['graces'])|set(source_team['graces']))
        team['grace_history_known'] &= source_team['grace_history_known']
        if 'native_grace_count' in source_team:
            team['native_grace_count']=max(team.get('native_grace_count',0),source_team['native_grace_count'])
        team['rescue_expiries'].extend(t+delta/1000 for t in source_team.get('rescue_expiries',[]) if t*1000>original['now_ms'])
        team['rescue_seen'].extend(account+'|'+key for key in source_team.get('rescue_seen',[]))
        for name in ('parry_seen','native_proc_seen','rune_opportunity_seen'):
            for key,fingerprint in original.get(name,{}).items():
                state.setdefault(name,{})[account+'|'+key]=canonical(shift_times(mapped(json.loads(fingerprint)),delta))
        for identity,fingerprint in original.get('native_growth_seen',{}).items():
            owner,trigger=json.loads(identity);request=json.loads(fingerprint)
            if owner!=player or request.get('player')!=player:raise ValueError('Native growth receipt owner mismatch')
            state['native_growth_seen'][canonical([shared,trigger])]=canonical(shift_times(mapped(request),delta))
        for decision in report['decisions']:
            key=decision['key'];request=json.loads(decision['request']);result=json.loads(decision['result'])
            if key.startswith(('generated:','imported:')):
                prefix,item=key.split(':',1);new_key=prefix+':'+items[item]
            elif key.startswith('upgrade:'):
                item,tier=key[len('upgrade:'):].rsplit(':',1);new_key='upgrade:'+items[item]+':'+tier
            elif key.startswith('native-growth:'):
                identity=json.loads(key[len('native-growth:'):])
                if identity[0]!=player or request.get('player')!=player:raise ValueError('Native growth decision owner mismatch')
                new_key='native-growth:'+canonical([shared,identity[1]])
            elif key.startswith('rune-opportunity:'):
                new_key='rune-opportunity:'+account+'|'+key[len('rune-opportunity:'):]
            else:raise ValueError('Unsupported decision requires explicit handover: '+key)
            decisions.append(dict(key=new_key,request=canonical(shift_times(mapped(request),delta)),result=canonical(mapped(result))))
        aliases[account]=dict(player=shared,source_player=player,items=items,source=copy.deepcopy(report['source']))
        cursors[account]=dict(event=report['event_through'],decision=report['decision_through'],local_time_ms=original['now_ms'],clock_offset=delta)
    if 'native_grace_count' in team:team['grace_history_known']=True
    cap=core.config['darknightSpecialCosts']['rescueHpPenalty']['maxStacks']
    team['rescue_expiries']=sorted(team['rescue_expiries'])[-cap:]
    if len({d['key'] for d in decisions})!=len(decisions):raise ValueError('Checkpoint decisions collide')
    return dict(v=1,binding=copy.deepcopy(binding),state=state,decisions=decisions,aliases=aliases,source_cursors=cursors)
