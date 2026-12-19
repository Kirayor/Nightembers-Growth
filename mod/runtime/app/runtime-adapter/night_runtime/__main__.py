import argparse
import importlib
import importlib.util
import json
import sys
import time
from pathlib import Path

from .backend import ReplayBackend
from .bridge import Bridge
from .protocol import ROOT, canonical
from .store import Store
from .telemetry import TelemetryFeed, serve


def load_rules(entry,database=None):
    module, attribute = entry.rsplit(":", 1)
    if module.endswith(".py"):
        path = Path(module).resolve()
        sys.path.insert(0, str(path.parent))
        spec = importlib.util.spec_from_file_location("nightembers_rule_plugin", path)
        loaded = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = loaded
        spec.loader.exec_module(loaded)
    else:
        loaded = importlib.import_module(module)
    value = getattr(loaded, attribute)
    rules = value() if callable(value) and not hasattr(value, "handle_event") else value
    if isinstance(rules, type):
        rules = rules(str(database)) if database else rules()
    if not hasattr(rules, "handle_event"):
        raise ValueError("B entry must provide handle_event(event)")
    return rules


def main(argv=None):
    parser = argparse.ArgumentParser(description="Nightembers A bridge: explicit replay and read-only game probes")
    commands = parser.add_subparsers(dest="command", required=True)
    probe = commands.add_parser("probe")
    probe.add_argument("--output", type=Path)
    probe.add_argument("--label", default="baseline")
    probe.add_argument("--catalog", type=Path)
    probe.add_argument("--observations", type=Path, default=ROOT/"runtime-adapter/run/observations")
    live = commands.add_parser("serve")
    live.add_argument("--output", type=Path, default=ROOT/"runtime-adapter/run/telemetry.json")
    live.add_argument("--port", type=int, default=18742)
    # Continuous service never writes an unbounded inventory capture every tick.
    profile = commands.add_parser("prepare-native")
    profile.add_argument("--exe", type=Path, required=True)
    profile.add_argument("--output", type=Path, default=ROOT/"runtime-adapter/build")
    host=commands.add_parser("stage-host")
    host.add_argument("--output",type=Path,required=True)
    host.add_argument("--phase-probe",action="store_true",help="stage one native scheduler registration probe; effects stay disabled")
    host.add_argument('--inventory-results',action='store_true',help='explicitly enable paired inventory capture in this new staged bootstrap; does not install it')
    host.add_argument('--capture-seconds',type=int,default=600)
    native_probe=commands.add_parser("native-probe")
    native_probe.add_argument("--output",type=Path)
    concentrated=commands.add_parser("concentrated-probe")
    concentrated.add_argument("--output",type=Path,required=True)
    concentrated.add_argument("--seconds",type=int,default=180)
    concentrated.add_argument("--collector",type=Path)
    concentrated.add_argument("--actor",type=lambda text:int(text,0))
    concentrated.add_argument('--invocations',action='store_true')
    replay = commands.add_parser("replay")
    replay.add_argument("input", type=Path, help="JSON object with actors and events; all events must have origin=replay")
    replay.add_argument("--rules", required=True, help="B module:factory or absolute_file.py:factory")
    replay.add_argument("--journal", type=Path, required=True)
    replay.add_argument("--rules-db", type=Path, help="B's separate durable state database")
    replay.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "probe":
        result = TelemetryFeed(args.output).probe(label=args.label, catalog=args.catalog, observation_dir=args.observations)
        print(canonical(result))
    elif args.command == "serve":
        print(canonical({"telemetry": "http://127.0.0.1:"+str(args.port)+"/v1/telemetry", "file": str(args.output), "read_only": True}), flush=True)
        serve(TelemetryFeed(args.output), port=args.port)
    elif args.command == "prepare-native":
        from .native_profile import prepare
        result = prepare(args.exe, args.output)
        print(canonical({key: result[key] for key in ("status", "callable", "hook")}))
    elif args.command == "stage-host":
        from .stage_host import stage
        print(canonical(stage(args.output,phase_probe=args.phase_probe,inventory_results=args.inventory_results,capture_seconds=args.capture_seconds)))
    elif args.command == "native-probe":
        try:
            sys.path.insert(0,str(ROOT/"reinforcement-flow"))
            from process_reader import process_info
            from .host_probe import capture_host
            result=capture_host(process_info())
        except (OSError,RuntimeError,ValueError) as exc:
            result={"status":"unavailable","reason":str(exc),"game_started":False}
        if args.output:
            args.output.parent.mkdir(parents=True,exist_ok=True)
            args.output.write_text(canonical(result),encoding="utf-8")
        print(canonical(result))
    elif args.command == "concentrated-probe":
        from .concentrated_probe import record
        print(canonical(record(args.output,seconds=args.seconds,collector=args.collector,actor=args.actor,invocations=args.invocations)))
    elif args.command == "replay":
        data = json.loads(args.input.read_text(encoding="utf-8-sig"))
        args.journal.parent.mkdir(parents=True, exist_ok=True)
        store = Store(str(args.journal)); backend = ReplayBackend()
        for actor in data.get("actors", []):
            backend.actor(**actor)
        if args.rules_db:args.rules_db.parent.mkdir(parents=True,exist_ok=True)
        rules=load_rules(args.rules,args.rules_db)
        bridge = Bridge(store,rules,backend)
        for item in data.get("items",[]):
            item_id=bridge.identities.stable("item",item["run"],item["token"],evidence="replay",domain_id=item["id"])
            previous=bridge.identities.item(item_id)
            if not previous:
                bridge.identities.update_item(item_id,owner=item["owner"],definition=item["definition"],quality=item["quality"])
        output = []
        try:
            for event in data["events"]:
                output.append({"event": event["id"], "result": bridge.handle_event(event), "telemetry": bridge.telemetry(event["run"], event["player"])})
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(canonical({"origin": "replay", "game_applied": False, "results": output}), encoding="utf-8")
            print(canonical({"events": len(output), "origin": "replay", "game_applied": False, "output": str(args.output)}))
        finally:
            bridge.close(); store.close()
            if hasattr(rules,"close"):rules.close()


if __name__ == "__main__":
    main()
