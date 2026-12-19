"""Select the next native ordinary cost in the isolated smithing trial."""
from pathlib import Path
import argparse
import json
import os
import tempfile

FIRST_COST = "native.6850800"
SELECTION = "next-negative.txt"
SPECIAL_SELECTION = "next-special-negative.txt"
SPECIAL_LABELS = {
    "flask_fp": "喝圣杯瓶扣专注", "flask_pair": "喝圣杯瓶累积两种异常",
    "rune_burden": "持有卢恩降低攻击", "grace_burden": "开启赐福降低攻击",
    "rune_proc": "攻击时概率损失卢恩", "critical": "致命一击伤害降低",
    "combo_fatigue": "连击降低精力恢复", "poison_rot": "中毒、腐败反噬",
    "bleed_frost": "出血、冻伤反噬", "sleep_madness": "睡眠、发狂反噬",
    "team_rescue": "获救后全队生命上限降低", "full_hp_attack": "满血时降低攻击",
    "partial_fp_attack": "专注未满时降低攻击",
}


def focused_specials():
    return json.loads(Path(__file__).with_name("focused-specials.json").read_text(encoding="utf-8"))


def focused_ordinary():
    return json.loads(Path(__file__).with_name("focused-ordinary.json").read_text(encoding="utf-8"))


def names(config):
    candidates = config["ordinaryNegativePolicy"]["nativeExpansion"]["resolvedCandidates"]
    labels = {c["key"]: c["name"] for c in candidates if c["key"] != "native.8520000"}
    return {FIRST_COST: labels.pop(FIRST_COST), **labels}


def next_cost(db, labels, selection):
    try:
        choice = selection.read_text(encoding="ascii").strip() if selection else ""
    except FileNotFoundError:
        choice = ""
    assigned = dict(db.execute("SELECT key, count FROM negative_trial_assignments"))
    key = choice if choice in labels else min(labels, key=lambda k: assigned.get(k, 0))
    db.execute("""INSERT INTO negative_trial_assignments(key,count) VALUES(?,1)
                  ON CONFLICT(key) DO UPDATE SET count=count+1""", (key,))
    return key


def choose(state, special=False):
    from trial_rules import TrialRules
    trial = TrialRules(":memory:")
    try:
        labels = {} if special else names(trial.config)
        if not special and state.name=="FirstDropNegatives":
            labels={key: labels[key] for key in focused_ordinary()}
        for key, title in labels.items():
            category = trial.ordinary.entries[key]
            if category.get("native_fixed_attribute_pair"):
                variant = category["original_variants"][0]
                amounts = set(variant["original_attribute_changes"][str(variant["attachment_id"])].values())
                if len(amounts) == 1 and title.startswith("降低"):
                    value = amounts.pop()
                    labels[key] = "、".join(f"{stat}{value:+d}" for stat in title[2:].split("、"))
        if special:
            labels = {key: SPECIAL_LABELS.get(key, key) for key in (focused_specials() if state.name=="FirstDropNegatives" else trial.config["specialNegativePool"]["keys"])}
    finally:
        trial.close()
    state.mkdir(parents=True, exist_ok=True)
    selection = state / (SPECIAL_SELECTION if special else SELECTION)
    current = selection.read_text(encoding="ascii").strip() if selection.is_file() else ""
    print(("特殊负面" if special else "普通负面") + "测试 · 当前：" + labels.get(current, "自动轮换"))
    print("0  自动轮换（优先安排次数最少的词条）")
    for i, label in enumerate(labels.values(), 1):
        print(f"{i:2}  {label}")
    while True:
        value = input("输入编号并回车；直接回车保留当前设置：").strip()
        if not value:
            return
        if value.isascii() and value.isdecimal() and 0 <= int(value) <= len(labels):
            break
        print(f"请输入 0 到 {len(labels)}。")
    index = int(value)
    key = list(labels)[index-1] if index else "auto"
    with tempfile.NamedTemporaryFile(dir=state, mode="w", encoding="ascii", delete=False) as out:
        temporary = Path(out.name)
        out.write(key)
    try:
        os.replace(temporary, selection)
    finally:
        temporary.unlink(missing_ok=True)
    print("已设置：" + labels.get(key, "自动轮换") + ("。下次黄昏升暗夜时生效。" if special else "。下次强化适用的祝福武器时生效。"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path)
    parser.add_argument("--special", action="store_true")
    args = parser.parse_args()
    choose(args.state, args.special)
