"""Interpret stable native output IDs, without treating stages as kill counts."""
from collections import Counter

def growth_observation(frames,catalog):
 if len(frames)<2:raise ValueError('需要至少两帧读取')
 identity=('pid','base','actor','data')
 first=frames[0]
 if any(f.get('status')!='ok' or any(not f.get(k) or f[k]!=first.get(k) for k in identity) for f in frames):
  raise ValueError('采样过程中角色或进程变化，需要重新采集')
 chains={}
 for e in catalog['effects']:
  if not e.get('rows') or 'priority' not in e:continue
  key=e['base']
  if key not in chains:chains[key]={'effect':e,'sources':[]}
  chains[key]['sources'].append(e['attach'])
 relevant={r['id'] for c in chains.values() for r in c['effect']['rows']}
 counts=[Counter(x for x in f['effects'] if x in relevant) for f in frames]
 if any(c!=counts[0] for c in counts[1:]):raise ValueError('成长效果正在变化，需要重新采集')
 outputs=[]
 for c in chains.values():
  e=c['effect'];active=[(i,r) for i,r in enumerate(e['rows']) if r['id'] in counts[0]]
  if not active:continue
  for i,row in active:
   outputs.append(dict(effect_id=row['id'],name=e['name'],output_stage=i+1,
    catalog_fields=row['fields'],at_or_above_cap=i+1>=e['capKills'],
    possible_source_attaches=sorted(set(c['sources'])),occurrences=counts[0][row['id']],
    ambiguous_output=len(active)!=1 or counts[0][row['id']]!=1,
    confirmed_kills=None,weapon_ownership_verified=False))
 return dict(**{k:first[k] for k in identity},outputs=outputs,confirmed_kills=None,
             note='档位与目录参数匹配；不等于实际击杀数或单把武器归属。目录参数不是内存参数回读。')
