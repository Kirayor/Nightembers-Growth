"""Keep one ordered observation sequence; never combine stale later steps."""
from capture_items import compare

ORDER=('before','upgraded','dropped','picked')

def accept(snapshots,key,result):
 index=ORDER.index(key)
 invalidated=[step for step in ORDER[index:] if step in snapshots]
 for step in invalidated:del snapshots[step]
 snapshots[key]=result
 return invalidated

def analyze(snapshots):
 pairs=[]
 for left,right in zip(ORDER,ORDER[1:]):
  if left in snapshots and right in snapshots:
   pairs.append(dict(before=left,after=right,result=compare(snapshots[left],snapshots[right])))
 return dict(pairs=pairs,complete=all(k in snapshots for k in ORDER),
             comparable_sequence=len(pairs)==3 and all(p['result']['comparable'] for p in pairs),
             verified_write_layout=False,verified_identity_across_drop=False,
             note='完整四步记录仍只是定位证据；不据此自动写入武器或确认防重抽。')
