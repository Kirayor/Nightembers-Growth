"""Standalone Growth. Read the same profile as the native first-drop resolver."""
from pathlib import Path


def profile_bytes(config):
    odds = config["reinforcement"]
    values = {
        "DropPercent": config["formalDistribution"]["appearancePercent"],
        "BlueDuskPercent": odds["blessing_to_blue"].get("twilight", 0),
        "PurpleDuskPercent": odds["blessing_to_purple"].get("twilight", 0),
        "PurpleDarknightPercent": odds["blessing_to_purple"].get("darknight", 0),
        "DuskToDarknightPercent": odds["twilight_to_purple"].get("darknight", 0),
    }
    lines = ["; Whole percentages 0-100. Restart the game after edits.",
             "; PurpleDuskPercent + PurpleDarknightPercent must not exceed 100.",
             "[Growth]", *(f"{key}={value}" for key, value in values.items())]
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def apply_profile(config, path):
    # Both readers use Win32 INI parsing (including Unicode installation paths).
    from ctypes import create_unicode_buffer, windll
    read = windll.kernel32.GetPrivateProfileStringW
    filename = str(Path(path).resolve())
    def percent(key, default):
        buf = create_unicode_buffer(16)
        n = read("Growth", key, "", buf, len(buf), filename)
        if 0 < n <= 3 and buf.value.isascii() and buf.value.isdecimal():
            value = int(buf.value)
            if value <= 100:
                return value
        return default

    config["formalDistribution"]["appearancePercent"] = percent("DropPercent", 35)
    odds = config["reinforcement"]
    blue = percent("BlueDuskPercent", odds["blessing_to_blue"].get("twilight", 0))
    dusk = percent("PurpleDuskPercent", odds["blessing_to_purple"].get("twilight", 0))
    dark = percent("PurpleDarknightPercent", odds["blessing_to_purple"].get("darknight", 0))
    advance = percent("DuskToDarknightPercent", odds["twilight_to_purple"].get("darknight", 0))
    odds["blessing_to_blue"] = {"twilight": blue, "blessing": 100-blue}
    if dusk + dark <= 100:
        odds["blessing_to_purple"] = {"twilight": dusk, "darknight": dark, "blessing": 100-dusk-dark}
    odds["twilight_to_purple"] = {"darknight": advance, "twilight": 100-advance}
