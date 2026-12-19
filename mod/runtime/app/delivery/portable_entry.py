"""Frozen standard-library host, with versioned A/B/C source next to the exe."""
import argparse
import ast
import ctypes
import datetime
import http.server
import importlib.util
import json
import os
from pathlib import Path
import queue
import runpy
import secrets
import socketserver
import sqlite3
import struct
import sys
import threading
import tkinter
import tomllib
import tomli_w
import uuid


def roots():
    if getattr(sys, "frozen", False):
        bundle = Path(sys.executable).resolve().parent
        return bundle, bundle / "app"
    return Path(__file__).resolve().parent, Path(__file__).resolve().parents[1]


def setup(app):
    for relative in ("runtime-adapter", "gameplay-core", "reinforcement-flow", "content-delivery", "display-ui", "delivery"):
        sys.path.insert(0, str(app / relative))


def offline_check(app):
    """Check shipped dependencies using the real modules; never inspect a process."""
    from gameplay_core import GameplayCore
    if hasattr(GameplayCore,'bootstrap_team_growth'):
        import team_growth_checkpoint
        assert Path(team_growth_checkpoint.__file__).resolve() == (app/'gameplay-core/team_growth_checkpoint.py').resolve()
    if hasattr(GameplayCore,'catch_up_team_growth'):
        import team_growth_catchup
        assert Path(team_growth_catchup.__file__).resolve() == (app/'gameplay-core/team_growth_catchup.py').resolve()
    from night_runtime.live_team_identity import LiveIdentity
    if hasattr(LiveIdentity,'begin_growth_handover'):
        from night_runtime import team_growth_handover
        assert Path(team_growth_handover.__file__).resolve() == (app/'runtime-adapter/night_runtime/team_growth_handover.py').resolve()
    if hasattr(LiveIdentity,'activate_shared_growth'):
        from night_runtime import team_shared_growth
        assert Path(team_shared_growth.__file__).resolve() == (app/'runtime-adapter/night_runtime/team_shared_growth.py').resolve()
    if hasattr(LiveIdentity,'attach_shared_native'):
        from night_runtime import shared_native_loop
        assert Path(shared_native_loop.__file__).resolve() == (app/'runtime-adapter/night_runtime/shared_native_loop.py').resolve()
    from night_runtime.backend import ReplayBackend
    from night_runtime.bridge import Bridge
    from night_runtime.store import Store
    from night_runtime.native_codec import NativeEffectCodec
    from overlay import format_telemetry
    from capture_runtime import capture  # import only: do not call
    from night_runtime.concentrated_probe import record  # import only
    from weapon_sources import WeaponSourceResolver
    from attachment_resources import load_attachment_resources, resolve_attachment_resources
    from night_runtime.solo_service import SoloRuntime, load_codec
    from night_runtime.team_service import TeamService
    # Import and assemble only. Never start the services during the offline check.
    assert callable(SoloRuntime) and callable(TeamService)
    assert isinstance(load_codec(), NativeEffectCodec)
    import probe_install
    assert Path(probe_install.__file__).resolve() == (app / "delivery/probe_install.py").resolve()
    for profile in ("vanilla", "arms-anew-moreweapons"):
        resolver = WeaponSourceResolver(profile)
        definition = next(key for key, fields in resolver.weapons.items() if fields.get("attackBasePhysics", 0) > 0)
        observation = {"item": "check", "definition": definition, "quality": 0}
        assert resolver.prepare(**observation)["status"] == "waiting_evidence"
        assert resolver.prepare(**observation, source="enemy", source_verified=True,
                                observed_capabilities={"element": True, "fp": True})["status"] == "ready"
    store = Store(); core = GameplayCore(":memory:", randbelow=lambda _: 0)
    backend = ReplayBackend(); backend.actor("check", "p", epoch=1)
    bridge = Bridge(store, core, backend)
    try:
        item = bridge.identities.stable("item", "check", "creation:portable-check", evidence="replay")
        bridge.identities.update_item(item, owner="p", definition=1, quality=0)
        events = [("session.start", {"profile": "vanilla", "players": ["p"], "actor_epoch": 1}, {}),
                  ("weapon.acquired", {"definition": 1, "quality": 0, "capabilities": ["physical", "charged"],
                   "affix": {"archetype": 10, "kind": "blessing", "ordinary": None, "special": None}}, {"item": item}),
                  ("weapon.equipped", {"held": True, "hand": "right"}, {"item": item}),
                  ("enemy.defeated", {"enemy": "test:enemy", "eligible_players": ["p"]}, {})]
        for index, (kind, payload, extra) in enumerate(events, 1):
            result = bridge.handle_event({"v": 1, "id": str(index), "run": "check", "player": "p", "time_ms": index,
                                          "origin": "replay", "type": kind, "payload": payload, **extra})
        view = core.snapshot("check", "p")
        per_item = view.get("growth_scope") == "run/durable-item"
        if per_item:
            assert view["item_growth"] == {item: 1} and view["family_growth"] == {}
        else:
            assert view["family_growth"] == {"10": 1}
        intent = next(i for i in result["intents"] if i["kind"] == "effect.upsert")
        mapping = json.loads((app / "content-delivery/scratch/native-content-map.json").read_text(encoding="utf-8"))
        encoded = NativeEffectCodec(mapping)(intent, {"origin": "replay", "team_actor_slot": 0, "native_source": -1})
        assert len(encoded) > 16
        display = format_telemetry(bridge.telemetry("check", "p"))
        assert isinstance(display, str) and display
        shield = bridge.identities.stable("item", "check", "creation:portable-parry", evidence="replay")
        bridge.identities.update_item(shield, owner="p", definition=30000000, quality=0)
        parry_events = [
            ("weapon.acquired", {"definition": 30000000, "quality": 0, "capabilities": ["physical"],
             "affix": {"archetype": "shield_parry_growth", "kind": "blessing", "ordinary": None, "special": None}}, {"item": shield}),
            ("weapon.equipped", {"held": True, "hand": "left"}, {"item": shield}),
            ("parry.resolved", {"parry_id": "portable:parry", "success": True, "success_verified": True,
             "source_kind": "shield_parry_skill", "source_verified": True, "source_item": shield,
             "resolution_kind": "melee_parry"}, {})]
        for index, (kind, payload, extra) in enumerate(parry_events, 5):
            result = bridge.handle_event({"v": 1, "id": str(index), "run": "check", "player": "p", "time_ms": index,
                                          "origin": "replay", "type": kind, "payload": payload, **extra})
            if kind == "weapon.acquired":
                attachment = next(i for i in result["intents"] if i["kind"] == "attachment.replace" and i.get("item") == shield)
        telemetry = bridge.telemetry("check", "p")
        if per_item:
            assert telemetry["growth_scope"] == "run/durable-item"
            assert telemetry["item_growth"] == {item: 1, shield: 1}
            assert telemetry["family_growth"] == {}
        else:
            assert telemetry["family_growth"]["shield_parry_growth"] == 1
        telemetry["selected_item"] = {"item": shield, "name": "小圆盾"}  # Replay selection, never a game observation.
        parry_display = format_telemetry(telemetry)
        label = ("本装备成功弹反成长" if per_item else
                 "家族共享成功弹反成长" if telemetry.get("growth_scope") == "run/player/positive-archetype"
                 else "本局成功弹反成长")
        assert label + "：1 次" in parry_display
        assert core.config["eventGrowthFamilies"]["shield_parry_growth"]["name"] in parry_display
        parry_intent = next(i for i in result["intents"] if i["kind"] == "effect.upsert"
                            and i["payload"].get("logical_key") == "positive.shield_parry_growth")
        assert len(NativeEffectCodec(mapping)(parry_intent, {"origin": "replay", "team_actor_slot": 0, "native_source": -1})) > 16
        attachments = load_attachment_resources(app / "content-delivery/attachment-resources.json")
        keys = resolve_attachment_resources(attachment["payload"]["affix"], attachment["payload"]["affix_quality"], attachments["attachment_ids"])
        assert keys == ["attachment.positive.shield_parry_growth.blessing.white"]
        assert attachments["attachment_ids"][keys[0]] == 9801204
        # Tcl initialization verifies packaged Tcl resources without a visible window.
        tcl = tkinter.Tcl(); tcl.call("info", "patchlevel")
        return {"status": "offline_ok", "origin": "replay", "game_applied": False,
                "checked": ["B rules and SQLite", "A bridge", "C native codec and formatter", "shield parry config, event, template and display", "saved affix tier and portable attachment resolver", "portable source catalogs for both profiles", "single-player assembly and team service imports (not started)", "capture imports", "Tcl runtime"]}
    finally:
        bridge.close(); core.close(); store.close()


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    bundle, app = roots(); setup(app)
    parser = argparse.ArgumentParser(description="Nightembers 便携工具（候选整合／集中采样）")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="仅检查便携依赖和离线连接，不读取游戏")
    probe = sub.add_parser("install-probe", help="在新目录生成独立采样配置，原配置保持原样")
    probe.add_argument("--base-profile", type=Path, required=True)
    probe.add_argument("--destination", type=Path, required=True)
    capture_mode = probe.add_mutually_exclusive_group()
    capture_mode.add_argument("--inventory-results", action="store_true", help="选择启动后限时捕获库存调用前后及返回值的独立探针配置；默认不启用")
    capture_mode.add_argument("--lineage-results", action="store_true", help="选择领取与强化专用采集配置；需要包含完整五站点采集的工具包")
    capture_mode.add_argument("--lifecycle-results", action="store_true", help="选择开局、续局与领取强化的七站点采集配置；不启用玩法效果")
    capture_mode.add_argument("--continuous-events", action="store_true", help="选择整局常驻只读事件来源；不启用玩法效果，不自动启动游戏")
    capture_mode.add_argument("--effect-results", action="store_true", help="选择效果与属性计算结果采集；不启用效果写入，不启动游戏")
    undo = sub.add_parser("rollback", help="只移除此工具创建且未被改动的探针文件")
    undo.add_argument("receipt", type=Path)
    sample = sub.add_parser("sample", help="进入角色场景后运行一次集中采样，不启动游戏")
    sample.add_argument("--seconds", type=int, default=180)
    sample.add_argument("--output", type=Path)
    sample.add_argument("--invocations", action="store_true", help="读取已加载兼容宿主的调用入口及返回结果；不安装钩子、不启用效果")
    overlay = sub.add_parser("overlay", help="显示实际遥测文件，缺少观测时显示未知")
    overlay.add_argument("telemetry", type=Path, nargs="?", default=bundle / "state/solo/telemetry.json",
                         help="默认查看本工具单人辅助程序的当前状态，也可指定记录文件")
    solo = sub.add_parser("solo", help="运行单人辅助程序；缺少真实游戏接口时仅显示等待，不会启动游戏")
    solo.add_argument("--state-dir", type=Path, default=bundle / "state/solo")
    solo.add_argument("--port", type=int, default=18742)
    solo.add_argument("--interval", type=float, default=.25)
    solo.add_argument("--diagnose", action="store_true", help="只检查装配，不查找游戏、不创建状态库")
    solo.add_argument("--team-identity-trace", type=Path, help="在现有连接记录本机账号、连接编号与局身份，不启用队伍效果")
    solo.add_argument("--team-identity-peers", type=Path, help="读取配对配置；shared_native_mainline 显式开启血嗜联机主线实验")
    identity = sub.add_parser("team-identity-review", help="对照两至三名玩家的身份记录，不确认为实时队伍")
    identity.add_argument("traces", type=Path, nargs='+')
    team = sub.add_parser("team-replay", help="开发用队伍回放服务，不是真实游戏联机入口")
    team.add_argument("--config", type=Path, required=True)
    team.add_argument("--journal", type=Path, required=True)
    team.add_argument("--rules-db", type=Path)
    team.add_argument("--events", type=Path)
    sub.add_parser("lineage-check", help="检查领取强化采集器依赖，不读取游戏")
    lineage = sub.add_parser("lineage-sample", help="记录新领取和相邻强化；工具未就绪时直接停止，不安装或启动游戏")
    lineage.add_argument("--output", type=Path)
    lineage.add_argument("--seconds", type=int, default=180)
    sub.add_parser("lifecycle-check", help="检查开局续局采集器依赖，不读取游戏")
    sub.add_parser("event-check", help="检查常驻事件读取器依赖，不读取游戏")
    sub.add_parser("effect-check", help="检查效果结果采集器依赖，不读取游戏")
    effect = sub.add_parser("effect-sample", help="记录已加载效果采集器的数据；不安装、不启动游戏")
    effect.add_argument("--output", type=Path)
    effect.add_argument("--seconds", type=int, default=180)
    lifecycle = sub.add_parser("lifecycle-sample", help="记录新开局、换图、结束和续局；不会安装或启动游戏")
    lifecycle.add_argument("--output", type=Path)
    lifecycle.add_argument("--seconds", type=int, default=300)
    args = parser.parse_args(argv)
    if args.command == "check":
        result = offline_check(app)
    elif args.command == "install-probe":
        from probe_install import install_probe
        result = install_probe(bundle, args.base_profile, args.destination, inventory_results=args.inventory_results,
                               lineage_results=args.lineage_results, lifecycle_results=args.lifecycle_results,
                               continuous_events=args.continuous_events, effect_results=args.effect_results)
    elif args.command == "rollback":
        from probe_install import rollback
        result = rollback(args.receipt)
    elif args.command == "sample":
        from night_runtime.concentrated_probe import record
        output = args.output or bundle / "records" / datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        print("采样期间可切换手持/备用装备、喝瓶、连续攻击后停手。沙盒强化若要返回选敌界面，可以跳过或记录场景切换；不测试丢弃重捡。", flush=True)
        result = record(output, seconds=args.seconds, collector=bundle / "helpers/collector.exe", invocations=args.invocations)
    elif args.command == "solo":
        from night_runtime.solo_service import main as run_solo
        state = args.state_dir.resolve()
        arguments = ["--journal", str(state / "bridge.sqlite"), "--rules-db", str(state / "rules.sqlite"),
                     "--output", str(state / "telemetry.json"), "--port", str(args.port), "--interval", str(args.interval)]
        if args.diagnose:
            arguments.append("--diagnose")
        if args.team_identity_trace:
            arguments.extend(["--team-identity-trace", str(args.team_identity_trace.resolve())])
        if args.team_identity_peers:
            arguments.extend(["--team-identity-peers", str(args.team_identity_peers.resolve())])
        return run_solo(arguments)
    elif args.command == "team-identity-review":
        from night_runtime.team_identity import review
        result = review(args.traces)
    elif args.command == "team-replay":
        from night_runtime.team_service import main as run_team
        arguments = ["--config", str(args.config), "--journal", str(args.journal)]
        for option, value in (("--rules-db", args.rules_db), ("--events", args.events)):
            if value is not None:
                arguments.extend((option, str(value)))
        return run_team(arguments)
    elif args.command in ("lineage-check", "lineage-sample", "lifecycle-check", "lifecycle-sample", "event-check", "effect-check", "effect-sample"):
        mode = args.command.split('-')[0]
        entry = bundle / (mode + "-host" if mode in ("event", "effect") else "probe-host-" + mode) / "capture.py"
        if not entry.is_file():
            parser.error("此工具包没有所选采集器，请使用包含该采集器的新包。")
        if args.command.endswith("-check"):
            sys.argv = [str(entry), "--diagnose"]
        else:
            output = args.output or bundle / "records" / datetime.datetime.now().strftime(mode + "-%Y%m%d-%H%M%S")
            sys.argv = [str(entry), "--output", str(output), "--seconds", str(args.seconds)]
        runpy.run_path(str(entry), run_name="__main__")
        return
    else:
        sys.argv = [str(app / "display-ui/overlay.py"), str(args.telemetry)]
        runpy.run_path(sys.argv[0], run_name="__main__")
        return
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        print("操作未完成：" + str(error), file=sys.stderr)
        sys.exit(1)
