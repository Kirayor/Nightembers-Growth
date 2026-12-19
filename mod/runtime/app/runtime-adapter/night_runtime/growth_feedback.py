"""Cosmetic at-most-once outbox after B growth and changed native output."""
import json
import math
import struct
from .protocol import canonical
from .growth_view import PER_ITEM,item_counts

OFFSETS=(56,60,64,68,476)


def bits(fields):
    if not isinstance(fields,list) or len(fields)!=5:return None
    result={}
    for value in fields:
        if (value.get('offset') not in OFFSETS or value.get('format')!=1 or
            type(value.get('bits')) is not int or not 0<=value['bits']<2**32 or value['offset'] in result):return None
        real=struct.unpack('<f',struct.pack('<I',value['bits']))[0]
        if not math.isfinite(real) or real<1:return None
        result[value['offset']]=value['bits']
    return result if set(result)==set(OFFSETS) else None


class GrowthFeedback:
    def __init__(self,runtime):self.r=runtime;self.latest=None

    def before(self):
        r=self.r
        if r.backend.origin!='game' or not hasattr(r.backend.client,'growth_feedback'):return None
        run,player=r.backend.scope;view=r.rules.snapshot(run,player)
        status=r.backend.client.production_status()
        if not status.get('ready') or status.get('proof_flags')!=63:return None
        old=next((v for v in status.get('active_effects',[]) if v.get('source_key')=='positive:3'),None)
        actual=bits(old.get('fields')) if old else {offset:0x3f800000 for offset in OFFSETS}
        if actual is None:return None
        if view.get('growth_scope')==PER_ITEM:
            counts=item_counts(view,'3')
            return {'growth_scope':PER_ITEM,'item_counts':counts,'bits':actual} if counts is not None else None
        return {'count':view.get('family_growth',{}).get('3',0),'bits':actual}

    def after(self,event,before,result):
        r=self.r
        if before is None or not isinstance(result,dict) or event.get('kind')!=22 or event.get('state')!=1 or not event.get('equipment_valid'):return
        run,player=r.backend.scope;view=r.rules.snapshot(run,player)
        per_item=before.get('growth_scope')==PER_ITEM
        if per_item:
            after_counts=item_counts(view,'3')
            if after_counts is None or not any(after_counts.get(item,-1)>count for item,count in before['item_counts'].items()):return
        elif view.get('growth_scope')==PER_ITEM or view.get('family_growth',{}).get('3',0)<=before['count']:return
        active=next((v for v in view.get('active_effects',[]) if v.get('source_key')=='positive:3'),None)
        if not active:return
        intent=next((v for v in result.get('intents',[]) if v.get('id')==active.get('intent_id') and
            v.get('kind')=='effect.upsert' and v.get('source_key')=='positive:3' and v.get('player')==player),None)
        if not intent:return
        ack=next((v for v in result.get('acks',[]) if v.get('intent_id')==intent['id'] and v.get('origin')=='game' and v.get('status')=='applied'),None)
        observed=ack.get('observed',{}) if ack else {}
        if observed.get('native_id')!=9600037 or observed.get('native_source')!=16 or observed.get('present') is not True:return
        actual=bits(observed.get('fields'))
        if actual is None:return
        comparisons=[(struct.unpack('<f',struct.pack('<I',actual[o]))[0],struct.unpack('<f',struct.pack('<I',before['bits'][o]))[0]) for o in OFFSETS]
        if any(after<prior for after,prior in comparisons) or not any(after>prior for after,prior in comparisons):return
        key='growth-feedback:'+run+':'+player+':'+str(r.info['process_started'])+':'+str(event['actor_epoch'])+':'+str(event['call_id'])+':3'
        if r.store.db.execute('SELECT 1 FROM meta WHERE key=?',(key,)).fetchone():return
        row=r.store.db.execute('SELECT body FROM meta WHERE key=?',('native-ticket:'+str(r.info['process_started'])+':'+intent['id'],)).fetchone()
        if not row:return
        request={'process_started':r.info['process_started'],'actor_key':event['actor_key'],'actor_epoch':event['actor_epoch'],
            'steam_id':event['steam_id'],'sequence':event['sequence'],'call_id':event['call_id'],'ticket':int(row[0]),
            'source_revision':intent['expected']['source_revision']}
        record={'request':request,'intent_id':intent['id'],'status':'prepared','before_bits':before['bits'],'after_bits':actual}
        if per_item:record.update(growth_scope=PER_ITEM,before_item_counts=before['item_counts'],after_item_counts=after_counts)
        else:record.update(before_count=before['count'],after_count=view['family_growth']['3'])
        r.store.db.execute('INSERT INTO meta VALUES(?,?)',(key,canonical(record)))
        try:
            receipt=r.backend.client.growth_feedback(request)
            record.update(status='queued' if receipt['status']==0 else 'invoked' if receipt['status'] in (1,2) else 'refused',receipt=receipt)
        except Exception as exc:record.update(status='unavailable',reason=str(exc))
        r.store.db.execute('UPDATE meta SET body=? WHERE key=?',(canonical(record),key));self.latest=record

    def poll(self):
        r=self.r
        if r.backend.origin!='game' or not r.backend.client or not hasattr(r.backend.client,'growth_feedback_poll'):return
        for key,body in r.store.db.execute("SELECT key,body FROM meta WHERE key LIKE 'growth-feedback:%' AND json_extract(body,'$.status')='queued'").fetchall():
            record=json.loads(body);q=record['request']
            if not r.info or q['process_started']!=r.info['process_started']:continue
            try:receipt=r.backend.client.growth_feedback_poll(q['call_id'])
            except Exception as exc:self.latest={'status':'unavailable','reason':str(exc)};continue
            if receipt['status']==0:continue
            record.update(status='invoked' if receipt['status'] in (1,2) else 'refused',receipt=receipt)
            r.store.db.execute('UPDATE meta SET body=? WHERE key=?',(canonical(record),key));self.latest=record
