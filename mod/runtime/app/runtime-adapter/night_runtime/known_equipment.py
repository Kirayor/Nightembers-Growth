"""Verified known-item presence and hands without claiming unknown slots empty."""
from .backend import Stale,Unavailable


def observe(source,snapshot,equipment=None):
    r=source.r;run,player=r.backend.scope;ids=r.ingress.ids
    equipment=source.equipment if equipment is None else equipment;handles=equipment['handles'];selected=equipment['selected_slots']
    if len(handles)!=6 or len(selected)!=2 or not 0<=selected[0]<3 or not 3<=selected[1]<6:
        raise Unavailable('known_equipment_layout_unavailable')
    known={};by_handle={};unconfirmed_handles=set()
    seen_items={};seen_handles=set()
    for raw in snapshot['items']:
        item=ids.item_id(run,raw['token'])
        if not item:continue
        handle=raw['handle']
        if item in seen_items:
            unconfirmed_handles.update((seen_items[item],handle))
        if handle in seen_handles:
            unconfirmed_handles.add(handle)
        seen_items[item]=handle
        seen_handles.add(handle)
        state=ids.item(item)
        if (state['owner'],state['definition'],state['revision'])!=(player,raw['definition'],raw['item_revision']):
            unconfirmed_handles.add(handle)
            continue
        known[item]={'present':raw['handle'] in handles,'handle':raw['handle'],'definition':raw['definition'],'revision':raw['item_revision']}
        by_handle[raw['handle']]=item
    for handle in unconfirmed_handles:
        by_handle.pop(handle,None)
    known={item:known[item] for item in by_handle.values()}
    marker=source.marker or {};frame=marker.get('current_equipment') or {}
    raw_frame=(marker.get('current_valid') and (marker.get('process_started'),marker.get('actor_key'),marker.get('actor_epoch'))==
        (r.info['process_started'],snapshot['actor']['key'],snapshot['actor']['epoch']) and frame.get('handles')==handles and
        frame.get('selected_slots')==selected and 0<=marker['read_ms']-frame['read_ms']<2500)
    entries={v['receipt']['handle']:v for v in source.entries};slots=[]
    for index,handle in enumerate(handles):
        if handle==0xffffffff:slots.append({'slot':index,'classification':'empty'});continue
        if handle in unconfirmed_handles:
            slots.append({'slot':index,'classification':'unknown','handle':handle})
            continue
        if handle in by_handle:slots.append({'slot':index,'classification':'managed','item':by_handle[handle]});continue
        entry=entries.get(handle)
        if entry is None and raw_frame:
            value=marker['current_items'][index]
            if value['handle']==handle:entry={'receipt':value,'metadata':{'custom_id':value['custom_id']}}
        reason=None;attachments=None;custom_id=None
        if entry is not None:
            rec=entry['receipt'];attachments=rec.get('attachments')
            custom_id=(entry.get('metadata') or {}).get('custom_id')
            if isinstance(attachments,list) and len(attachments)==3 and all(type(a) is int for a in attachments) and type(custom_id) is int:
                reason=source._outside_reason(rec,snapshot['creation_source'],entry)
        if reason:slots.append({'slot':index,'classification':'unmanaged','reason':reason})
        else:slots.append({'slot':index,'classification':'unknown','handle':handle,
            'custom_id':custom_id,'attachments':attachments if isinstance(attachments,list) else None})
    hands={};hands_known={}
    for index,hand in enumerate(('left','right')):
        slot=selected[index]
        if equipment['selected'][index]!=handles[slot]:raise Stale('known_equipment_selected_changed')
        fact=slots[slot];hands_known[hand]=fact['classification']!='unknown'
        if hands_known[hand]:hands[hand]=fact.get('item')
    return {'equipment_presence':{item:value['present'] for item,value in known.items()},'known_bindings':known,
        'held_slots':hands,'held_known':hands_known,'unknown_slots':[v for v in slots if v['classification']=='unknown'],
        'slots':slots,'selected_slots':list(selected)}
