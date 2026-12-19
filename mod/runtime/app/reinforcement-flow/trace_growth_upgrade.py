"""Bounded read-only trace: item records and actor effects on one timeline."""
import argparse,json,queue,subprocess,threading,time,datetime
from pathlib import Path
from capture_items import capture,ROOT

def record_trace(output,seconds=120):
 if not 1<=seconds<=300:raise ValueError('Trace duration must be 1..300 seconds')
 output=Path(output);output.mkdir(parents=True,exist_ok=False)
 events=queue.Queue(maxsize=256)
 overflow=[0]
 p=subprocess.Popen([str(ROOT/'prototypes/live-status/collector.exe')],stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,text=True,encoding='utf-8',creationflags=subprocess.CREATE_NO_WINDOW)
 start=time.monotonic()
 def pump():
  for line in p.stdout:
   try:value=json.loads(line)
   except ValueError:value={'status':'invalid_collector_output'}
   try:events.put_nowait((time.monotonic(),value))
   except queue.Full:overflow[0]+=1
 threading.Thread(target=pump,daemon=True).start()
 count=0;next_item=start;latest=None;last_state=None
 try:
  with (output/'timeline.jsonl').open('w',encoding='utf-8') as log:
   while time.monotonic()-start<seconds:
    if p.poll() is not None:raise RuntimeError('Effect collector stopped')
    try:
     stamp,snapshot=events.get(timeout=.2);latest=(stamp,snapshot)
     log.write(json.dumps(dict(kind='effects',elapsed=stamp-start,snapshot=snapshot),ensure_ascii=False)+'\n');log.flush()
     state=snapshot.get('status')
     if state!=last_state:print('collector:',state,flush=True);last_state=state
    except queue.Empty:pass
    if time.monotonic()<next_item:continue
    next_item=time.monotonic()+1
    if not latest or latest[1].get('status')!='ok' or time.monotonic()-latest[0]>2:continue
    begin=time.monotonic();path=output/f'items-{count:04d}.json'
    try:
     snap=capture('trace',path,include_effect_cache=True)
     log.write(json.dumps(dict(kind='items',elapsed_start=begin-start,elapsed_end=time.monotonic()-start,
                file=path.name,pid=snap['pid'],process_started=snap['process_started'],
                actor_hint=latest[1]['actor'],actor_hint_elapsed=latest[0]-start,
                note='Effect and inventory samples are sequential, not atomic'),ensure_ascii=False)+'\n');log.flush()
     count+=1
    except (OSError,ValueError,RuntimeError) as exc:
     log.write(json.dumps(dict(kind='error',elapsed=time.monotonic()-start,message=str(exc)),ensure_ascii=False)+'\n');log.flush()
 finally:
  p.terminate();p.wait(timeout=5);p.stdout.close()
 print(json.dumps(dict(directory=str(output),item_snapshots=count,dropped_collector_samples=overflow[0],game_applied=False)),flush=True)

if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--seconds',type=int,default=120);parser.add_argument('--output')
 args=parser.parse_args()
 out=args.output or str(Path(__file__).parent/'observations'/('trace-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')))
 record_trace(out,args.seconds)
