"""Offline rules for a future runtime adapter. Does not read or write game memory."""
import json,math,secrets,sqlite3
AILMENTS=('poison','rot','bleed','frost','sleep','madness')
FRACTION=0.30

class PairLedger:
 def __init__(self,path):
  self.db=sqlite3.connect(path)
  self.db.execute('CREATE TABLE IF NOT EXISTS flask_pairs (run TEXT,item TEXT,pair TEXT,PRIMARY KEY(run,item))')
 def close(self):self.db.close()
 def get_or_create(self,run,item,randbelow=secrets.randbelow):
  if not run or not item:raise ValueError('需要已确认的对局及武器实例身份')
  self.db.execute('BEGIN IMMEDIATE')
  try:
   found=self.db.execute('SELECT pair FROM flask_pairs WHERE run=? AND item=?',(run,item)).fetchone()
   if found:result=json.loads(found[0])
   else:
    pool=list(AILMENTS);result=[pool.pop(randbelow(len(pool))),pool.pop(randbelow(len(pool)))]
    self.db.execute('INSERT INTO flask_pairs VALUES(?,?,?)',(run,item,json.dumps(result)))
   self.db.commit();return result
  except Exception:self.db.rollback();raise

def on_flask(pair,thresholds,active,*,event_id,healing_flask_event,already_applied=(),fraction=FRACTION,immune=None,allow_unknown=False):
 if len(pair)!=2 or len(set(pair))!=2 or not set(pair)<=set(AILMENTS):raise ValueError('需要六种候选中的两种不同异常')
 if not event_id:raise ValueError('需要一次真实喝瓶事件的唯一标识')
 if type(healing_flask_event) is not bool:raise ValueError('喝瓶事件尚未确认')
 if not healing_flask_event or event_id in already_applied:
  return dict(event=event_id,increments={},skipped={},game_applied=False)
 if isinstance(fraction,bool) or not isinstance(fraction,(int,float)) or not 0<fraction<=1:raise ValueError('Invalid threshold fraction')
 increments={};skipped={}
 for name in pair:
  if type(active.get(name)) is not bool:
   if allow_unknown:skipped[name]='active_unknown';continue
   raise ValueError('异常是否已触发尚未确认，不能把未知当作未触发')
  if active[name]:skipped[name]='already_active';continue
  if immune is not None:
   if type(immune.get(name)) is not bool:
    if allow_unknown:skipped[name]='immunity_unknown';continue
    raise ValueError('异常免疫状态尚未确认')
   if immune[name]:skipped[name]='immune';continue
  threshold=thresholds.get(name)
  if isinstance(threshold,bool) or not isinstance(threshold,(int,float)) or not math.isfinite(threshold) or threshold<=0:
   if allow_unknown:skipped[name]='threshold_unknown';continue
   raise ValueError('缺少真实异常阈值')
  increments[name]=threshold*fraction
 return dict(event=event_id,increments=increments,skipped=skipped,game_applied=False,
             note='输出是待执行增量，不能写入活动异常的持续时间；成功执行后才能登记事件已应用。')
