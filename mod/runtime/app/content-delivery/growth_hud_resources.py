"""Map a verified real counter to a native display-only marker."""
import json
from pathlib import Path

DEFAULT=Path(__file__).resolve().parent/'growth-hud-contract.json'

class GrowthHudResources:
 def __init__(self,path=DEFAULT):
  self.data=json.loads(Path(path).read_text(encoding='utf-8-sig'))
  if self.data.get('schema')!=1 or len(self.data.get('groups',{}))!=35:raise ValueError('growth_hud_contract_invalid')
 def resolve(self,family,count,*,same_icon_ordinary_absent=None):
  group=self.data['groups'].get(family)
  if not isinstance(group,dict):raise ValueError('growth_hud_family_unknown')
  if type(count) is not int or count<0:raise ValueError('growth_hud_count_invalid')
  if family=='special.team_rescue' and count>9:raise ValueError('growth_hud_rescue_count_invalid')
  if count==0:return {'effect_id':None,'reason':'zero_count','preserve_benefit_icon':True}
  if count>group['maximum_exact']:return {'effect_id':None,'reason':'counter_out_of_range','preserve_benefit_icon':True}
  if same_icon_ordinary_absent is not True:return {'effect_id':None,'reason':'same_icon_source_not_excluded','preserve_benefit_icon':True}
  return {'effect_id':group['base']+count,'reason':'exact_counter','preserve_benefit_icon':True}

