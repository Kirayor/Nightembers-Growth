"""Atomic catch-up of committed local growth; no native dispatch or cutover."""
import copy
import json
import uuid

from team_growth_checkpoint import canonical


ALLOWED={'weapon.generated','weapon.acquired','weapon.upgraded','weapon.equipped','weapon.dropped',
         'resource.changed','growth.native_trigger','tick','combo.changed','player.died','session.start',
         'parry.resolved','grace.snapshot','grace.counter','player.rescued','flask.used','attack.rune_opportunity',
         'attack.native_proc','ailment.triggered','backlash.observed'}


def apply(core,binding,report):
    run=binding['run'];db=core.db
    row=db.execute('SELECT body FROM core_team_bootstrap WHERE run=?',(run,)).fetchone()
    if row is None:raise ValueError('Shared growth bootstrap required')
    seed=json.loads(row[0]);account=report.get('source',{}).get('account')
    if seed['binding']!=binding or account not in seed['aliases']:raise ValueError('Catch-up binding mismatch')
    alias=seed['aliases'][account]
    if (report.get('v')!=1 or report.get('kind')!='events' or report.get('run')!=run or report.get('team')!=binding['team'] or
        report.get('source')!=alias['source'] or report.get('player')!=alias['source_player'] or
        report.get('origin')!=seed['state']['origin'] or not isinstance(report.get('id'),str)):
        raise ValueError('Catch-up report source mismatch')
    encoded=canonical(report)
    db.execute('BEGIN IMMEDIATE')
    draw=core.randbelow
    def no_draw(_):raise ValueError('Catch-up requires the original saved decision; refusing a reroll')
    try:
        old=db.execute('SELECT body FROM core_team_reports WHERE run=? AND account=? AND id=?',(run,account,report['id'])).fetchone()
        if old:
            if old[0]!=encoded:raise ValueError('Catch-up report ID collision')
            db.commit()
            return dict(status='caught_up',duplicate=True,gameplay_authorized=False)
        row=db.execute('SELECT body FROM core_team_progress WHERE run=? AND account=?',(run,account)).fetchone()
        progress=json.loads(row[0]) if row else dict(seed['source_cursors'][account],items=alias['items'],
            source_time=None,shared_time=None,next_sequence=0)
        if (report.get('event_after'),report.get('decision_after'))!=(progress['event'],progress['decision']):
            raise ValueError('Catch-up source cursor gap')
        entries=report.get('events');decisions=report.get('decisions')
        if not isinstance(entries,list) or not 1<=len(entries)<=32 or not isinstance(decisions,list):
            raise ValueError('Catch-up batch shape invalid')
        for decision in decisions:
            if type(decision.get('rowid')) is not int or decision['rowid']<=progress['decision']:
                raise ValueError('Catch-up decision cursor reversed')
            json.loads(decision['request']);json.loads(decision['result'])
            db.execute('INSERT INTO core_team_decision_archive VALUES(?,?,?,?)',(run,account,decision['key'],canonical(decision)))
            progress['decision']=decision['rowid']
        if progress['decision']!=report.get('decision_through'):raise ValueError('Catch-up decision cursor mismatch')
        core.randbelow=no_draw
        namespace=uuid.UUID(run[4:])
        for entry in entries:
            raw=entry['event'];ordinal=entry['rowid'];kind=raw['type'];stamp=raw['time_ms']
            if (type(ordinal) is not int or ordinal<=progress['event'] or
                (raw.get('run'),raw.get('player'),raw.get('origin'))!=(alias['source']['local_run'],alias['source_player'],report['origin'])):
                raise ValueError('Catch-up event source mismatch')
            if kind not in ALLOWED and not (kind=='enemy.defeated' and report['origin']=='replay'):
                raise ValueError('Catch-up event requires a separate handover: '+kind)
            earliest=progress['source_time'] if progress['source_time'] is not None else progress['local_time_ms']
            if type(stamp) is not int or stamp<earliest:
                raise ValueError('Catch-up source time reversed; reconciliation required')
            if kind=='session.start':
                members=raw['payload'].get('players',[])
                if members!=[alias['source_player']] or raw['payload']['profile']!=seed['state']['profile']:
                    raise ValueError('Catch-up local session scope mismatch')
            if progress['source_time']!=stamp:
                progress.update(source_time=stamp,shared_time=max(core._load(run)['now_ms']+1,
                    stamp+seed['source_cursors'][account].get('clock_offset',0)),next_sequence=0)
            raw_item=raw.get('item')
            if raw_item is not None and raw_item not in progress['items']:
                if kind not in ('weapon.generated','weapon.acquired'):raise ValueError('Catch-up item alias missing')
                progress['items'][raw_item]='item:'+str(uuid.uuid5(namespace,canonical([account,raw_item])))
            mapping={alias['source_player']:alias['player'],**progress['items']}
            def mapped(value):
                if isinstance(value,dict):return {mapping.get(k,k):mapped(v) for k,v in value.items()}
                if isinstance(value,list):return [mapped(v) for v in value]
                return mapping.get(value,value) if isinstance(value,str) else value
            event=mapped(copy.deepcopy(raw))
            event.update(id='event:'+str(uuid.uuid5(uuid.NAMESPACE_URL,canonical([run,account,raw['id']]))),
                run=run,team=binding['team'],authority=binding['authority'],time_ms=progress['shared_time'],sequence=progress['next_sequence'])
            for name in ('parry_id','opportunity_id','native_trigger','rescue_id'):
                if name in event['payload']:event['payload'][name]=account+'|'+event['payload'][name]
            if kind=='backlash.observed':
                for value in event['payload'].get('groups',{}).values():
                    if isinstance(value,dict):value['expires_at_ms']+=event['time_ms']-stamp
            if db.execute('SELECT 1 FROM core_events WHERE run=? AND event=?',(run,event['id'])).fetchone():
                raise ValueError('Catch-up source event repeated outside its report')
            key=None;new_key=None;native_expected=None
            if kind in ('weapon.generated','weapon.acquired'):
                prefix='generated:' if kind=='weapon.generated' else 'imported:'
                key=prefix+raw_item;new_key=prefix+event['item']
            elif kind=='weapon.upgraded':
                suffix=':'+str(raw['payload']['to_quality']);key='upgrade:'+raw_item+suffix;new_key='upgrade:'+event['item']+suffix
            elif kind=='growth.native_trigger':
                identity=raw['payload']['trigger_id']
                key='native-growth:'+canonical([alias['source_player'],identity])
                new_key='native-growth:'+canonical([alias['player'],identity])
            elif kind=='attack.rune_opportunity':
                key='rune-opportunity:'+raw['payload']['opportunity_id']
                new_key='rune-opportunity:'+event['payload']['opportunity_id']
            if key:
                saved=db.execute('SELECT body FROM core_team_decision_archive WHERE run=? AND account=? AND key=?',(run,account,key)).fetchone()
                if saved:
                    decision=json.loads(saved[0]);request=mapped(json.loads(decision['request']));result=mapped(json.loads(decision['result']))
                    if kind in ('growth.native_trigger','attack.rune_opportunity'):
                        if request.get('time_ms')!=stamp:raise ValueError('Catch-up native decision time mismatch')
                        request['time_ms']=event['time_ms']
                    args=(canonical(request),canonical(result))
                    prior=db.execute('SELECT request,result FROM core_decisions WHERE run=? AND key=?',(run,new_key)).fetchone()
                    if prior and tuple(prior)!=args:raise ValueError('Catch-up saved decision conflicts')
                    if kind=='growth.native_trigger':native_expected=args
                    elif not prior:db.execute('INSERT INTO core_decisions VALUES(?,?,?,?)',(run,new_key,*args))
                elif kind in ('growth.native_trigger','attack.rune_opportunity'):
                    raise ValueError('Catch-up native growth decision missing')
            result=core._handle_event(event,transactional=False)
            if result['status']['buffered']:raise ValueError('Catch-up event dependency unresolved')
            if native_expected is not None:
                actual=db.execute('SELECT request,result FROM core_decisions WHERE run=? AND key=?',(run,new_key)).fetchone()
                if actual is None or tuple(actual)!=native_expected:
                    raise ValueError('Catch-up native equipment proof differs from saved credit')
            progress['event']=ordinal;progress['next_sequence']+=1
        if progress['event']!=report.get('event_through'):raise ValueError('Catch-up event cursor mismatch')
        db.execute('INSERT OR REPLACE INTO core_team_progress VALUES(?,?,?)',(run,account,canonical(progress)))
        db.execute('INSERT INTO core_team_reports VALUES(?,?,?,?)',(run,account,report['id'],encoded))
        db.commit()
        return dict(status='caught_up',duplicate=False,source_cursors={k:progress[k] for k in ('event','decision')},
                    aliases=progress['items'],gameplay_authorized=False)
    except Exception:
        db.rollback();raise
    finally:core.randbelow=draw
