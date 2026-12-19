"""Selected-equipment overlay reading one contract-v1 JSON telemetry file.

The producer is external; this component neither scans nor writes game memory.
"""
import argparse
import ast
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT/'release-candidate-config.json').read_text(encoding='utf-8-sig'))
LABELS = json.loads((ROOT/'release-baseline.json').read_text(encoding='utf-8-sig'))['labels']
LABELS['randomChanceValue'] = '触发概率'
_namespace={'labels':LABELS,'attacks':['physicsAttackRate','magicAttackRate','fireAttackRate','thunderAttackRate','darkAttackRate'],'re':__import__('re')}
_tree=ast.parse((ROOT/'revise_blessings.py').read_text(encoding='utf-8-sig'))
for _node in _tree.body:
    if isinstance(_node,ast.FunctionDef) and _node.name=='describe':
        exec(compile(ast.Module(body=[_node],type_ignores=[]),'describe','exec'),_namespace)
TEXT_PATH = ROOT/'content-delivery/scratch/text-catalog.json'
TEXT_CATALOG = {x['key']:x for x in json.loads(TEXT_PATH.read_text(encoding='utf-8-sig'))} if TEXT_PATH.exists() else {}
NEGATIVE_NAMES = {'hp':'生命上限降低','fp':'专注上限降低','stamina':'精力上限降低',
 'physical_taken':'物理承伤增加','element_taken':'属性承伤增加','element_attack':'属性攻击降低',
 'fp_cost':'专注消耗增加','runes':'卢恩获取减少','resistance':'异常抵抗降低',
 'attribute_pair':'双属性降低','critical':'致命攻击降低','combo_fatigue':'连击疲劳',
 'full_hp_attack':'满血时攻击力降低 5%','partial_fp_attack':'专注值未满时攻击力降低 5%',
 'rune_burden':'卢恩负担','grace_burden':'赐福负担','poison_rot':'毒腐反噬',
 'bleed_frost':'冻血反噬','sleep_madness':'睡眠发狂反噬','team_rescue':'安定的代价',
 'flask_fp':'血瓶扣除专注','flask_pair':'血瓶异常累积','rune_proc':'攻击消耗卢恩'}

REASONS={
 'first_observation_pending':'正在等待第一条游戏记录',
 'selection_binding_unverified':'还没有确认选中的装备',
 'replay_selection_not_supplied':'这份回放没有记录选中的装备',
 'native_field_unverified':'游戏中的实际数值尚未确认',
 'actor_activation_unverified':'尚未确认角色身上的实际效果',
 'replay_value_not_supplied':'这份回放没有记录该数值',
 'durable_session_player_and_native_hooks_unverified':'尚未确认游戏会话和角色',
 'verified_game_hook_unavailable':'尚未取得游戏内的确认信息',
}
def human_reason(value, default='尚未取得相关记录'):
    if not isinstance(value,str) or not value:return default
    if value in REASONS:return REASONS[value]
    if __import__('re').search(r'[A-Za-z_]',value):return '暂时无法确认，请在详细信息中查看原因'
    return value

def status_text(data):
    if data['origin']=='replay':return '回放记录（不是当前游戏）'
    return {'waiting':'等待游戏记录','connected':'已收到游戏数据',
            'unavailable':'暂未取得游戏状态','read_only_candidates':'等待确认游戏状态',
            'disconnected':'连接已断开','stale':'记录已过期','scene_changed':'场景已变化'}.get(data.get('status'),'游戏状态待确认')

def field_lines(fields, filters=None):
    if not isinstance(fields,dict) or not fields: return '未知（无数值观测）'
    known={k:v for k,v in fields.items() if k in LABELS and isinstance(v,(int,float)) and not isinstance(v,bool)}
    if not known:return '未知（效果字段未识别）'
    unknown=len(known)!=len(fields)
    chance=None
    if not isinstance(filters,dict) or filters.get('stateInfo')!=2121:
        chance=known.pop('randomChanceValue',None)
    if filters:
        try:
            text=_namespace['describe'](known,filters) if known else ''
            if chance is not None:text+=('；' if text else '')+f'触发概率{chance:g}%'
            if filters.get('stateInfo')==0 and all(filters.get(k)==1 for k in ('magParamChange','miracleParamChange','shamanParamChange')):
                text='魔法、祷告及相关施法攻击：'+text
            return text+(' 部分效果未知。' if unknown else '')
        except (KeyError,TypeError,ValueError):return '未知（动作条件或数值不完整）'
    try:
        text=_namespace['describe'](known,{}) if known else ''
        if chance is not None:text+=('；' if text else '')+f'触发概率{chance:g}%'
        return text+(' 部分效果未知。' if unknown else '')
    except (KeyError,TypeError,ValueError):return '未知（效果数值不完整）'

def actual_observations(data):
    reason=data.get('reason') if isinstance(data.get('reason'),str) else '未观测'
    attributes=data.get('actual_attributes') if isinstance(data.get('actual_attributes'),dict) else {}
    resources=data.get('resources') if isinstance(data.get('resources'),dict) else {}
    names={'vigor':'生命力','mind':'集中力','endurance':'耐力','strength':'力气',
           'dexterity':'灵巧','intelligence':'智力','faith':'信仰','arcane':'感应'}
    result=[]
    for key,label in names.items():
        value=attributes.get(key)
        if isinstance(value,dict):
            why=value.get('reason') or reason;value=value.get('value')
        else:why=reason
        why=human_reason(why)
        result.append(label+' '+(str(value) if type(value) is int else '未知（'+str(why)+'）'))
    lines=[]
    for key,label in [('hp','生命'),('fp','专注'),('stamina','精力'),('runes','卢恩')]:
        value=resources.get(key)
        if isinstance(value,dict) and type(value.get('current')) in (int,float):
            maximum=value.get('maximum');shown=str(value['current'])
            if type(maximum) in (int,float):shown+='/'+str(maximum)
        else:shown='未知（'+human_reason(value.get('reason') if isinstance(value,dict) and value.get('reason') else reason)+'）'
        lines.append(label+' '+shown)
    return '角色实际资源：'+'；'.join(lines)+'\n角色实际属性：'+'；'.join(result)

def observed_field_lines(effect):
    filters=effect.get('filters')
    if isinstance(filters,dict):
        return field_lines(effect.get('fields'),filters)
    return field_lines(effect.get('fields'),{})+' 条件未知（未提供有效的实际过滤条件）。'

def format_telemetry(data, *, stale=False, details=True):
    if not isinstance(data,dict) or data.get('v') != 1 or data.get('origin') not in ('game','replay') or any(k not in data for k in ('status','run','player')):
        raise ValueError('不是 contract v1 遥测')
    origin=status_text(data)
    if stale or data.get('stale') or data.get('status') in ('stale','scene_changed','disconnected'):
        return origin + ' · 数据已过期\n\n选中装备：未知（遥测已过期）'
    if data['origin']=='game' and data.get('status')!='connected':
        return origin+'\n\n选中装备：未知（'+human_reason(data.get('reason'),'尚未取得可靠的游戏记录')+'）'
    selection=data.get('selected_item')
    if not isinstance(selection,dict) or selection.get('item') is None:
        reason=selection.get('reason') if isinstance(selection,dict) else data.get('reason')
        text=origin+'\n\n选中装备：未知（'+human_reason(reason,'还没有确认选中的装备')+'）'
        return text+('\n\n'+actual_observations(data) if details else '')
    if ('owner' in selection and selection['owner']!=data.get('player')) or (
        data['origin']=='game' and (not data.get('player') or selection.get('owner')!=data['player'])):
        return origin+'\n\n选中装备：未知（装备归属未确认）'
    for epoch in ('actor_epoch','binding_epoch','scene_id'):
        if data['origin']=='game' and (selection.get(epoch) is None or data.get(epoch) is None):
            return origin+'\n\n选中装备：未知（场景或角色尚未确认）'
        if (epoch in selection and selection[epoch] is None and data.get(epoch) is not None) or (
            epoch in data and data[epoch] is None and selection.get(epoch) is not None):
            return origin+'\n\n选中装备：未知（场景或角色尚未确认）'
        if selection.get(epoch) is not None and data.get(epoch) is not None and selection[epoch]!=data[epoch]:
            return origin+'\n\n选中装备：未知（场景或角色已变化）'
    item=selection['item']
    weapons=data.get('weapons')
    matches=[w for w in weapons or [] if isinstance(w,dict) and w.get('item')==item]
    if len(matches)!=1:
        text=origin+'\n\n选中装备：'+str(selection.get('name') or '名称未知')+'\n词条：未知（未找到唯一的选中物品记录）'
        return text+('\n\n'+actual_observations(data) if details else '')
    weapon=matches[0]
    if 'owner' in weapon and weapon['owner']!=data.get('player'):
        return origin+'\n\n选中装备：未知（装备归属未确认）'
    affix=weapon.get('affix')
    display_name=selection.get('name') or weapon.get('name') or '武器名称未知'
    result=[origin, '装备：'+str(display_name)]
    if not isinstance(affix,dict):
        result.append('词条：未知（物品记录未提供词条）')
        if details:result.append(actual_observations(data))
        return '\n\n'.join(result)
    family=affix.get('archetype');family_key=str(family)
    if family_key=='prosthesis':name=CONFIG['prosthesisBlessing']['name']
    elif family_key=='shield_parry_growth':
        name=CONFIG.get('eventGrowthFamilies',{}).get(family_key,{}).get('name','豪的祝福')
    elif family_key.isdecimal() and 0<=int(family_key)<len(CONFIG['archetypes']):name=CONFIG['archetypes'][int(family_key)]['name']
    else:name='名称未知'
    kind=affix.get('kind')
    if kind in ('blessing','twilight','darknight'):
        name=name.replace('祝福',{'blessing':'祝福','twilight':'黄昏','darknight':'暗夜'}[kind])
    else:name+='（形态未知）'
    result.append('正面：'+name)
    scope=data.get('growth_scope')
    count_label=('本装备成长次数' if scope=='run/durable-item' else
                 '家族共享成长次数' if scope=='run/player/positive-archetype' else '成长次数')
    if family_key=='shield_parry_growth':
        result.append('成长条件：指定武器战技成功近战弹反；普通防御、空放、执行者技艺和魔法反射不计。')
        progress=weapon.get('growth_progress')
        if isinstance(progress,dict) and progress.get('kind')=='shield_parry_success' and type(progress.get('count')) is int and progress['count']>=0:
            result.append(f"{'本装备成功弹反成长' if scope=='run/durable-item' else '家族共享成功弹反成长' if scope=='run/player/positive-archetype' else '本局成功弹反成长'}：{progress['count']} 次")
        else:result.append(('本装备成功弹反成长' if scope=='run/durable-item' else '家族共享成功弹反成长' if scope=='run/player/positive-archetype' else '本局成功弹反成长')+'：未知（未提供弹反成长计数）')
        rule=CONFIG.get('eventGrowthFamilies',{}).get(family_key)
        if isinstance(rule,dict):
            quality=weapon.get('affix_quality')
            if isinstance(quality,str):quality={'white':0,'blue':1,'purple':2,'gold':3}.get(quality)
            if kind=='darknight' and type(rule.get('darknightReferenceCount')) is int:
                result.append(f"暗夜成长基准：成功弹反 {rule['darknightReferenceCount']} 次。")
            elif type(quality) is int and quality in (0,1,2,3):
                caps=rule.get('growthCaps')
                if isinstance(caps,list) and len(caps)==3 and type(caps[min(quality,2)]) is int:
                    result.append(f'该品质成长基准：成功弹反 {caps[min(quality,2)]} 次。')
    elif family_key.isdecimal() and 0<=int(family_key)<len(CONFIG['archetypes']):
        progress=weapon.get('growth_progress')
        if isinstance(progress,dict) and progress.get('kind') in ('native_trigger_or_legacy_enemy','enemy_defeated'):
            count=progress.get('count')
        elif 'growth_progress' not in weapon:
            count=weapon.get('kills')
        else:count=None
        result.append(f'{count_label}：{count} 次' if type(count) is int and count>=0 else count_label+'：未知')
        quality=weapon.get('affix_quality')
        if kind=='darknight':result.append(f"暗夜成长基准：{CONFIG['darknight']['referenceKills']} 次。")
        elif type(quality) is int and quality in (0,1,2):result.append(f"词条品质成长上限：{CONFIG['growthCaps'][quality]} 次。")
        else:result.append('词条品质成长上限：未知（未提供词条品质）。')
    if scope=='run/durable-item' and (family_key=='shield_parry_growth' or family_key.isdecimal()):
        result.append('HUD：左右手当前武器分别显示成长次数，超过99时隐藏数字。')
    if scope=='run/durable-item':
        source=weapon.get('positive_source_fields')
        if 'positive_source_fields' not in weapon:
            shown='未知（未提供单件规则贡献）'
        elif source is None:
            shown='当前未参与同族效果'
        elif isinstance(source,dict) and not source:
            shown='尚无成长收益'
        else:
            shown=field_lines(source)
        condition=weapon.get('positive_condition_active')
        condition_label='满足' if condition is True else '未满足' if condition is False else '未知'
        result.append('本装备规则贡献（非实测）：'+shown+'\n规则条件：'+condition_label)
    ordinary=affix.get('ordinary');special=affix.get('special')
    neg=[]
    for entry in (ordinary,special):
        if isinstance(entry,dict):
            key=str(entry.get('key','unknown'));normalized='attribute_pair' if key.startswith('attribute_pair:') else key
            neg.append(NEGATIVE_NAMES.get(normalized,'代价未知'))
    if any(key not in affix for key in ('ordinary','special')):
        neg.append('部分代价未知（词条记录不完整）')
    result.append('负面：'+('、'.join(neg) if neg else '无（按词条记录）'))
    if isinstance(ordinary,dict):
        result.append('普通代价抽取记录（非实时）：'+field_lines(ordinary.get('fields')))
    if isinstance(special,dict):
        description=TEXT_CATALOG.get('special.'+str(special.get('key')),{}).get('description')
        result.append('暗夜代价说明：'+(description or '未知（说明目录未提供）'))
        if special.get('key')=='flask_pair':
            labels={'poison':'中毒','rot':'猩红腐败','bleed':'出血','frost':'冻伤','sleep':'睡眠','madness':'发狂'}
            pair=special.get('pair')
            result.append('固定异常：'+('、'.join(labels.get(x,'未知') for x in pair) if isinstance(pair,list) and len(pair)==2 else '未知（未提供抽取结果）'))
    planned=data.get('planned_effects'); observed=data.get('active_effects')
    planned_lines=[];observed_lines=[];safe_observed_lines=[]
    expected={'positive:'+family_key}
    for entry in (ordinary,special):
        if isinstance(entry,dict):
            key=str(entry.get('key',''));key='attribute_pair' if key.startswith('attribute_pair:') else key
            expected.add(('ordinary:' if entry is ordinary else 'special:')+key)
    role=family_key.isdecimal() and 13<=int(family_key)<=22
    for e in planned or []:
        if isinstance(e,dict) and e.get('source_key')=='attributes' and role:
            plan=e.get('planned') or {}
            planned_lines.append('角色属性合计（含其他来源，单件贡献未知）：'+field_lines(plan.get('fields')))
            continue
        if not isinstance(e,dict) or e.get('source_key') not in expected:continue
        plan=e.get('planned') or {};sources=plan.get('sources')
        if sources is not None and item not in sources:continue
        label=(('合并计划效果（含多件装备）' if scope=='run/durable-item' else '同族共享计划效果' if scope=='run/player/positive-archetype' else '同类计划效果（含多件装备）') if isinstance(sources,list) and len(sources)>1 else
               '计划效果（单件来源未确认）' if not isinstance(sources,list) else
               '正面' if e['source_key'].startswith('positive:') else '负面')
        planned_lines.append(label+'：'+field_lines(plan.get('fields'),plan.get('filters')))
    for e in observed or []:
        if isinstance(e,dict) and e.get('source_key')=='attributes' and role:
            text='角色属性合计（含其他来源，单件贡献未知）：'+observed_field_lines(e)
            observed_lines.append(text);safe_observed_lines.append(text)
            continue
        if isinstance(e,dict) and e.get('source_key') in expected:
            if isinstance(e.get('sources'),list) and item not in e['sources']:continue
            label=('正面' if e['source_key'].startswith('positive:') else '负面')
            sources=e.get('sources')
            if not isinstance(sources,list):
                label+='（同名效果，单件来源未确认）'
                safe_observed_lines.append('角色当前同类加成（可能来自多件装备）：'+observed_field_lines(e))
            elif len(sources)>1:
                label=('角色当前同类合计（含多件装备）' if scope=='run/durable-item' else
                       '角色当前同族共享效果' if scope=='run/player/positive-archetype' else '角色当前同类效果（含多件装备）')
                safe_observed_lines.append(label+'：'+observed_field_lines(e))
            else:safe_observed_lines.append(label+'：'+observed_field_lines(e))
            observed_lines.append(label+'：'+observed_field_lines(e))
    actual_missing='当前无该效果（本次观测）' if isinstance(observed,list) else '未知（'+human_reason(data.get('active_effects_reason'),'尚未确认角色身上的实际效果')+'）'
    heading='当前实际效果（回放记录，非当前游戏；同名来源可能共享）' if data['origin']=='replay' else '当前实际效果（同名来源可能共享）'
    shown=observed_lines if details else safe_observed_lines
    result.append(heading+'：\n'+('\n'.join(shown) if shown else actual_missing))
    result.append('规则计划（不代表已生效）：\n'+('\n'.join(planned_lines) if planned_lines else '未知（没有该装备的计划效果）'))
    for label,key in [('目录参数','catalog_values'),('该装备实际参数','actual_parameters')]:
        values=data.get(key);fields=None
        if isinstance(values,dict):
            if values.get('item')==item:fields=values.get('fields')
            elif isinstance(values.get(item),dict):fields=values[item].get('fields')
        result.append(label+'：'+(field_lines(fields) if fields else '未知（未提供选中装备的参数）'))
    if family_key in ('31','32'):result.append('激活条件：生命值不高于30%；成长不要求低血。')
    if family_key=='prosthesis':result.append('激活条件：连续攻击；断连消退。连击等级：未知（未提供观测）。')
    result.append(actual_observations(data))
    result.append('实际伤害：未知（契约未提供伤害观测）')
    observed_index=next(i for i,x in enumerate(result) if x.startswith('当前实际效果'))
    observed_part=result.pop(observed_index);result.insert(2,observed_part)
    if not details:
        hidden=('普通代价抽取记录','暗夜代价说明','规则计划','目录参数','该装备实际参数','激活条件','角色实际观测','角色实际资源','实际伤害')
        result=[part for part in result if not part.startswith(hidden)]
    return '\n\n'.join(result)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('telemetry', nargs='?', type=Path, default=ROOT/'runtime-adapter/run/telemetry.json', help='contract v1 JSON file produced by the runtime adapter')
    parser.add_argument('--interval-ms', type=int, default=500)
    parser.add_argument('--stale-seconds', type=float, default=3.0)
    args = parser.parse_args()
    if args.interval_ms < 100 or args.stale_seconds <= 0:
        parser.error('interval must be >= 100 ms and stale-seconds must be positive')
    import tkinter as tk
    root = tk.Tk()
    root.title('Nightembers 装备详情')
    root.attributes('-topmost', True)
    root.geometry('520x660')
    frame = tk.Frame(root, bg='#10151e'); frame.pack(fill='both', expand=True)
    header = tk.Label(frame, bg='#10151e', fg='#e4bd78', anchor='w'); header.pack(fill='x', padx=12, pady=6)
    body = tk.Text(frame, bg='#1c2633', fg='#e5e9f0', wrap='word', relief='flat', font=('Microsoft YaHei', 10), height=15)
    body.pack(fill='both', expand=True, padx=12, pady=(0,6))
    detail=tk.Text(frame,bg='#1c2633',fg='#c6d0de',wrap='word',relief='flat',font=('Microsoft YaHei',9),height=12)
    expanded=[False]
    def toggle():
        expanded[0]=not expanded[0]
        if expanded[0]:detail.pack(fill='both',expand=True,padx=12,pady=(0,12))
        else:detail.pack_forget()
        button.configure(text='收起详细信息' if expanded[0] else '展开详细信息')
    button=tk.Button(frame,text='展开详细信息',command=toggle);button.pack(anchor='w',padx=12,pady=(0,6))
    last = [None,None]
    def refresh():
        try:
            stamp = args.telemetry.stat().st_mtime
            data = json.loads(args.telemetry.read_text(encoding='utf-8-sig'))
            age = max(0, time.time() - stamp)
            captured = data.get('captured_at_unix_ms')
            if isinstance(captured, (int, float)):
                age = max(age, time.time() - captured / 1000)
            result = format_telemetry(data, stale=age > args.stale_seconds,details=False)
            extra = format_telemetry(data, stale=age > args.stale_seconds,details=True)
            extra += '\n\n原始记录（仅用于排查，可能已过期）：\n'+json.dumps(data,ensure_ascii=False,indent=2)
            status = f'记录更新于 {age:.1f} 秒前' + (' · 已过期' if age > args.stale_seconds else '')
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            status, result, extra = '等待游戏记录', '选中装备：未知（尚未取得可用记录）', '原始错误（仅用于排查）：\n'+str(exc)
        header.configure(text=status)
        if result != last[0]:
            body.configure(state='normal'); body.delete('1.0','end'); body.insert('1.0',result); body.configure(state='disabled'); last[0]=result
        if extra != last[1]:
            detail.configure(state='normal');detail.delete('1.0','end');detail.insert('1.0',extra);detail.configure(state='disabled');last[1]=extra
        root.after(args.interval_ms, refresh)
    refresh(); root.mainloop()

if __name__ == '__main__':
    main()
