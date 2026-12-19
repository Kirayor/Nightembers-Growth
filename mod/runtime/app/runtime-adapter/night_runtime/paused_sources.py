"""Settle old UID identity and archive old notices before replacement claims."""
from .backend import Stale,Unavailable
from .protocol import canonical

def archive_previous_binding(runtime,packets,actor):
    r=runtime;run=r.ingress.run;process=r.info['process_started'];steam=int(r.native_run.scope['account'].split(':')[-1]);saved=0
    previous=[]
    for name,packet in packets.items():
        if not packet or not packet.get('enabled')or packet['actor_epoch']>=actor['epoch']:continue
        owner=packet['actor_key'];epoch=packet['actor_epoch']
        key='observed-actor-key:'+run+':'+str(process)+':'+str(epoch)
        known=r.store.db.execute('SELECT body FROM meta WHERE key=?',(key,)).fetchone()
        if packet['process_started']!=process or not known or int(known[0])!=owner:continue
        # Transfer capture stops before overwriting an unacknowledged record.
        # Its frozen prefix can still be drained under the old actor identity.
        if packet.get('lost') and name!='transfer':raise Unavailable('previous_native_'+name+'_history_lost')
        previous.append((name,packet,owner,epoch))
    # Reuse normal UID/B identity import before any old-source ACK or new claim.
    for name,packet,owner,epoch in previous:
        if name=='transfer':r.transfer_ingress.consume_previous(packet)
    for name,packet,owner,epoch in previous:
        if name=='growth':saved+=r.native_growth_ingress.consume_previous(packet)
    for name,packet,owner,epoch in previous:
        if name in ('transfer','growth'):continue
        source_epoch=packet.get('source_epoch',0);cursor=packet['acknowledged'];last=packet['last_sequence']
        prefix='paused-native-source:'+name+':'+run+':'+':'.join(map(str,(process,owner,epoch,source_epoch)))+':'
        reader=getattr(r.backend.client,name+'_packet');acknowledge=getattr(r.backend.client,name+'_acknowledge')
        for _ in range(64):
            if cursor>=last:break
            page=reader(cursor)
            if tuple(page[k]for k in ('process_started','actor_key','actor_epoch'))!=(process,owner,epoch)or page.get('source_epoch',0)!=source_epoch or page.get('lost'):
                raise Stale('previous_native_'+name+'_scope_changed')
            if page['last_sequence']!=last or page['acknowledged']>cursor:raise Unavailable('previous_native_'+name+'_history_changed')
            if not page['records']:raise Unavailable('previous_native_'+name+'_archive_gap')
            with r.store.transaction():
                for event in page['records']:
                    if event['sequence']!=cursor+1 or tuple(event[k]for k in ('actor_key','actor_epoch','steam_id'))!=(owner,epoch,steam):
                        raise Stale('previous_native_'+name+'_record_changed')
                    body=canonical(dict(source=dict(process_started=process,actor_key=owner,actor_epoch=epoch,source_epoch=source_epoch),
                        event=event,disposition='archived-without-new-binding-credit-or-action'))
                    event_key=prefix+str(event['sequence']);old=r.store.db.execute('SELECT body FROM meta WHERE key=?',(event_key,)).fetchone()
                    if old and old[0]!=body:raise Stale('previous_native_'+name+'_archive_collision')
                    if not old:r.store.db.execute('INSERT INTO meta VALUES(?,?)',(event_key,body))
                    cursor=event['sequence'];saved+=1
            args=dict(process_started=process,actor_epoch=epoch,expected_ack=page['acknowledged'],consumed=cursor)
            if acknowledge(**args)!=1:raise Unavailable('previous_native_'+name+'_archive_ack_pending')
            if cursor>=last:break
        else:raise Unavailable('previous_native_'+name+'_archive_backlog')
    return saved
