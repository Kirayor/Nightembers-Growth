"""The single C-facing observation feed. Only this A module reads the process."""
import json
import os
import threading
import time
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .backend import UnboundGame
from .protocol import Contract, ROOT, canonical
from .diagnostic_files import write_snapshot


class TelemetryFeed:
    def __init__(self, output=None):
        self.output = Path(output) if output else None
        self.lock = threading.Lock()
        self.sequence = 0
        self.latest = None
        self.backend = UnboundGame()
        self.contract = Contract()
        self.disk_error = None

    def publish(self, value):
        with self.lock:
            self.sequence += 1
            value = dict(value, sequence=self.sequence, captured_at_unix_ms=time.time_ns()//1000000)
            if self.output:
                errors = []
                # Preserve the last live diagnostic before a disconnect/wait
                # replaces telemetry with an empty process observation.
                if value.get('status')!='connected' and (self.latest or {}).get('status')=='connected':
                    previous=self.output.with_name(self.output.stem+'-last-connected.json')
                    errors.append(write_snapshot(previous, canonical(self.latest)))
                errors.append(write_snapshot(self.output, canonical(value)))
                error = next((e for e in errors if e), None)
                if error:
                    value['diagnostic_output_error'] = error
                    if error != self.disk_error:
                        print('Diagnostic report write failed; runtime continues: '+error, file=sys.stderr)
                self.disk_error = error
            self.latest = value
        return value

    def snapshot(self):
        with self.lock:
            value = dict(self.latest) if self.latest else {"v": 1, "origin": "game", "status": "waiting", "run": None, "player": None,
                                                           "reason": "first_observation_pending"}
        age = time.time_ns()//1000000 - value.get("captured_at_unix_ms", time.time_ns()//1000000)
        value["sample_age_ms"] = age
        value["stale"] = age > 2500
        if value["stale"]:
            value["status"] = "stale"
        return value

    def probe(self, *, catalog=None, label="probe", observation_dir=None):
        # Keep imports local: C's feed client does not need process libraries.
        import sys
        flow = ROOT / "reinforcement-flow"
        if str(flow) not in sys.path:
            sys.path.insert(0, str(flow))
        from process_reader import process_info, ReadOnlyProcess
        data = {"v": 1, "origin": "game", "status": "unavailable", "run": None, "player": None,
                "reason": "durable_session_player_and_native_hooks_unverified", "label": label,
                **self.backend.observe(None, None), "weapons": None,
                "family_growth": None, "catalog_values": None, "actual_parameters": None,
                "growth_scope":None,"item_growth":None,"family_benefits":None,
                "pending_intents": [], "capabilities": self.backend.capabilities(self.contract)}
        try:
            info = process_info()
            with ReadOnlyProcess(info["pid"], info["process_started"]) as process:
                if not process.alive():
                    raise RuntimeError("original_process_exited")
            data["process"] = {key: info[key] for key in ("pid", "process_started", "base", "size")}
            data["status"] = "read_only_candidates"
            try:
                from .host_probe import capture_host
                data["native_host"]=capture_host(info)
            except (OSError,RuntimeError,ValueError) as exc:
                data["native_host"]={"status":"unavailable","reason":str(exc)}
            if catalog:
                if observation_dir is None:
                    raise ValueError("observation_directory_required_for_item_probe")
                from capture_items import capture
                output = Path(observation_dir) / (label + "-" + str(time.time_ns()) + ".json")
                capture_data = capture(label, output, catalog, include_effect_cache=True)
                # Never expose these as verified weapons or ownership.
                data["item_candidates"] = capture_data["records"]
                data["item_capture"] = str(output.resolve())
                data["item_capture_skipped"] = capture_data["skipped_records"]
        except (OSError, RuntimeError, ValueError) as exc:
            data["status"] = "waiting"
            data["reason"] = str(exc)
        return self.publish(data)


def make_server(feed, port=18742):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path not in ("/v1/telemetry", "/v1/capabilities"):
                self.send_error(404); return
            snapshot=feed.snapshot()
            value = snapshot if self.path == "/v1/telemetry" else snapshot['capabilities'] if 'capabilities' in snapshot else feed.backend.capabilities(feed.contract)
            data = canonical(value).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers(); self.wfile.write(data)

        def log_message(self, *_args):
            pass
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(feed, *, port=18742, interval=.5, catalog=None, observation_dir=None):
    server = make_server(feed, port)
    stopped = threading.Event()
    def sample():
        while not stopped.is_set():
            feed.probe(catalog=catalog, observation_dir=observation_dir)
            stopped.wait(interval)
    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    try:
        server.serve_forever(poll_interval=.25)
    finally:
        stopped.set(); server.server_close(); sampler.join(3)
