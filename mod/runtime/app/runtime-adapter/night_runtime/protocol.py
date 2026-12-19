"""Read the coordinator's contract; never maintain a second event catalogue."""
import json
import math
from pathlib import Path

from . import REVISION

ROOT = Path(__file__).resolve().parents[2]
ATTRIBUTES = ("vigor", "mind", "endurance", "strength", "dexterity", "intelligence", "faith", "arcane")


class Rejected(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class Contract:
    def __init__(self, root=ROOT):
        root = Path(root)
        self.spec = json.loads((root / "delivery/contract.json").read_text(encoding="utf-8-sig"))
        self.config = json.loads((root / "release-candidate-config.json").read_text(encoding="utf-8-sig"))
        if self.spec["version"] != 1 or self.spec["revision"] != REVISION:
            raise Rejected("contract_version_mismatch")
        if self.config["delivery"]["revision"] != REVISION:
            raise Rejected("config_revision_mismatch")
        self.revision = REVISION

    def validate(self, message, category):
        if not isinstance(message, dict):
            raise Rejected("message_must_be_object")
        spec = self.spec[category]
        if any(key not in message for key in spec["required"]):
            raise Rejected("missing_" + category + "_field")
        if message.get("v") != 1:
            raise Rejected("wire_version_mismatch")
        for key in ("id", "run", "player"):
            if not isinstance(message[key], str) or not message[key] or len(message[key]) > 256:
                raise Rejected("invalid_" + key)
        if not isinstance(message["payload"], dict):
            raise Rejected("payload_must_be_object")
        canonical(message)  # reject NaN/Infinity before persisting or sending
        if category == "event":
            if message["origin"] not in spec["originValues"]:
                raise Rejected("invalid_event_origin")
            kind = message["type"]
            if kind not in spec["types"]:
                raise Rejected("unknown_event_type")
            if any(key not in message["payload"] for key in spec["types"][kind]):
                raise Rejected("missing_event_payload_field")
            if type(message["time_ms"]) is not int or message["time_ms"] < 0:
                raise Rejected("invalid_monotonic_time")
            if kind.startswith("weapon.") and not message.get("item"):
                raise Rejected("weapon_event_requires_durable_item")
        else:
            if message["kind"] not in spec["kinds"]:
                raise Rejected("unknown_intent_kind")
            if not isinstance(message["source_key"], str) or not message["source_key"]:
                raise Rejected("missing_source_key")
            if "expected" in message and not isinstance(message["expected"], dict):
                raise Rejected("invalid_expected_identity")
        return message


def unknown(reason):
    return {"value": None, "reason": reason}


def actual_observation(raw, *, verified=False, reason="native_field_unverified"):
    """A cache ID or planned scalar must never become an actual attribute."""
    raw = raw or {}
    result = {"actual_attributes": {}, "resources": {}, "ailments": {}}
    for name in ATTRIBUTES:
        value = raw.get("actual_attributes", {}).get(name)
        valid = verified and type(value) is int and 0 <= value <= 999
        result["actual_attributes"][name] = {"value": value, "reason": None} if valid else unknown(reason)
    for name in ("hp", "fp", "stamina", "runes"):
        pair = raw.get("resources", {}).get(name)
        valid = verified and isinstance(pair, dict) and type(pair.get("current")) is int and pair["current"] >= (-100 if name == "stamina" else 0)
        if name != "runes":
            valid = valid and type(pair.get("maximum")) is int and pair["maximum"] > 0 and pair["current"] <= pair["maximum"]
        result["resources"][name] = dict(pair, reason=None) if valid else {"current": None, "maximum": None, "reason": reason}
    for name in ("poison", "rot", "bleed", "curse", "frost", "sleep", "madness"):
        data = raw.get("ailments", {}).get(name, {})
        limit, active = data.get("threshold"), data.get("active")
        valid = verified and isinstance(limit, (int, float)) and math.isfinite(limit) and limit > 0 and type(active) is bool
        result["ailments"][name] = dict(data, reason=None) if valid else {"threshold": None, "active": None, "reason": reason}
    return result

