"""Read B-owned per-item progress; never update a counter or infer a count."""

PER_ITEM='run/durable-item'


def item_counts(view,family):
    if view.get('growth_scope')!=PER_ITEM:return None
    reported=view.get('item_growth');weapons=view.get('weapons')
    if not isinstance(reported,dict) or not isinstance(weapons,list):return None
    counts={}
    for weapon in weapons:
        affix=weapon.get('affix')or{}
        if str(affix.get('archetype'))!=str(family):continue
        progress=weapon.get('growth_progress')
        if progress is None:continue
        item=weapon.get('item');value=progress.get('count')
        if not isinstance(item,str)or not item or type(value)is not int or value<0 or reported.get(item)!=value or item in counts:return None
        counts[item]=value
    return counts
