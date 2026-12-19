"""Summarize real scene boundaries, growth changes and observed upgrade candidates."""
import json
from pathlib import Path
from capture_items import compare
from observed_upgrade import preview

def analyze_trace(directory,catalog,rules):
 directory=Path(directory)
 relevant={e['listener'] for e in catalog['effects'] if 'listener' in e}
 relevant.update(r['id'] for e in catalog['effects'] for r in e.get('rows',[]))
 events=[];last_effect=None;previous_item=None;item_count=0;effect_count=0
 for line in (directory/'timeline.jsonl').read_text(encoding='utf-8').splitlines():
  if not line.strip():continue
  item=json.loads(line)
  if item['kind']=='effects':
   s=item['snapshot'];effect_count+=1
   state=(s.get('status'),s.get('pid'),s.get('actor'),tuple(sorted(x for x in s.get('effects',[]) if x in relevant)))
   if state!=last_effect:
    scene_changed=last_effect is not None and state[1:3]!=last_effect[1:3]
    if scene_changed or state[0]!='ok':previous_item=None
    events.append(dict(kind='actor_or_growth_change',elapsed=item['elapsed'],status=s.get('status'),
                       actor=s.get('actor'),scene_changed=scene_changed,effect_ids=list(state[3]),
                       confirmed_kills=None))
    last_effect=state
  elif item['kind']=='items':
   snapshot=json.loads((directory/item['file']).read_text(encoding='utf-8-sig'));item_count+=1
   if previous_item:
    delta=compare(previous_item,snapshot)
    if not delta['comparable']:
     events.append(dict(kind='inventory_gap',elapsed=item['elapsed_start'],reason=delta['reason']))
    elif delta['changed'] or delta['missing'] or delta['appeared']:
     upgrades=preview(previous_item,snapshot,catalog,rules)['events']
     events.append(dict(kind='inventory_change',elapsed=item['elapsed_start'],delta=delta,
                        upgrade_candidates=upgrades,actor_hint=item.get('actor_hint'),
                        ownership_verified=False))
   previous_item=snapshot
  elif item['kind']=='error':
   events.append(item);previous_item=None
 return dict(item_snapshots=item_count,effect_snapshots=effect_count,events=events,game_applied=False,
             note='角色对象变化单独记录。角色效果与物品读取并非原子采样；候选不能直接作为写入依据。')

if __name__=='__main__':
 import argparse
 from capture_items import DEFAULT_CATALOG
 p=argparse.ArgumentParser();p.add_argument('directory');a=p.parse_args()
 read=lambda x:json.loads(Path(x).read_text(encoding='utf-8-sig'))
 r=analyze_trace(a.directory,read(DEFAULT_CATALOG),read(Path(__file__).with_name('upgrade_rules.json')))
 out=Path(a.directory)/'summary.json';out.write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps(r,ensure_ascii=False))
