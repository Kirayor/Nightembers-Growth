"""Install a separate capture profile; never overwrite a game/mod/save file."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import tomllib
import uuid

import tomli_w

RECEIPT = "install-receipt.json"


def digest(path):
    # Used only to avoid deleting files changed after installation on rollback.
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def is_appcontainer():
    """An AppContainer can hide the running game from process enumeration."""
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    k.GetCurrentProcess.restype = w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    a.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    a.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
    token = w.HANDLE()
    if not a.OpenProcessToken(k.GetCurrentProcess(), 8, ctypes.byref(token)):
        raise OSError(ctypes.get_last_error(), "无法确认工具运行环境。")
    try:
        value = w.DWORD(); length = w.DWORD()
        if not a.GetTokenInformation(token, 29, ctypes.byref(value), ctypes.sizeof(value), ctypes.byref(length)):
            raise OSError(ctypes.get_last_error(), "无法确认进程枚举可见性。")
        return bool(value.value)
    finally:
        k.CloseHandle(token)


def require_game_closed():
    """Enumeration only; an access failure is not evidence the game is closed."""
    if os.name != "nt":
        raise RuntimeError("安装只支持 Windows。")
    if is_appcontainer():
        raise RuntimeError("当前运行在隔离沙箱中，无法确认游戏是否退出。请从资源管理器运行工具，或由总控在沙箱外执行。")
    from process_reader import PROCESSENTRY32W
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    k.CreateToolhelp32Snapshot.restype = w.HANDLE
    k.Process32FirstW.argtypes = [w.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k.Process32NextW.argtypes = k.Process32FirstW.argtypes
    k.CloseHandle.argtypes = [w.HANDLE]
    handle = k.CreateToolhelp32Snapshot(2, 0)
    if handle == ctypes.c_void_p(-1).value:
        raise OSError(ctypes.get_last_error(), "无法确认游戏是否已退出。")
    try:
        entry = PROCESSENTRY32W(); entry.dwSize = ctypes.sizeof(entry)
        ok = k.Process32FirstW(handle, ctypes.byref(entry))
        if not ok:
            raise OSError(ctypes.get_last_error(), "无法枚举游戏进程。")
        while ok:
            if entry.szExeFile.lower() == "nightreign.exe":
                raise RuntimeError("请正常退出游戏后再安装或回退。")
            ok = k.Process32NextW(handle, ctypes.byref(entry))
        if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
            raise OSError(ctypes.get_last_error(), "进程枚举未完成。")
    finally:
        k.CloseHandle(handle)


def within(root, relative):
    rel = Path(relative)
    if rel.is_absolute() or rel.drive or ".." in rel.parts:
        raise ValueError("安装清单包含越界路径。")
    result = (root / rel).resolve()
    if not result.is_relative_to(root.resolve()) or result == root.resolve():
        raise ValueError("安装路径越界。")
    return result


def derived_profile(original, base, host_path):
    data = tomllib.loads(original.decode("utf-8-sig"))
    if data.get("profileVersion") != "v1":
        raise ValueError("只支持 ME3 v1 配置。")
    if not any(s.get("game") in ("nr", "nightreign") for s in data.get("supports", [])):
        raise ValueError("配置未声明支持 Nightreign。")
    if not isinstance(data.get("savefile"), str) or not data["savefile"]:
        raise ValueError("原配置没有明确的隔离存档；请选用现有沙盒配置。")
    for category, keys in (("packages", ("path", "source")), ("natives", ("path",))):
        for entry in data.get(category, []):
            for key in keys:
                if key not in entry:
                    continue
                value = entry[key]
                if not isinstance(value, str) or "://" in value or "$" in value:
                    raise ValueError("不能安全迁移配置中的非本地路径：" + str(value))
                path = Path(value)
                path = path.resolve() if path.is_absolute() else (base / path).resolve()
                if not path.exists():
                    raise FileNotFoundError(path)
                if category == "natives" and path.name.lower() == "nightembers_runtime_gate.dll":
                    raise ValueError("原配置已经含有 Nightembers 探针；请使用未添加探针的配置。")
                entry[key] = path.as_posix()
    # A save filename is resolved by ME3 inside its save folder, not relative to
    # the profile. Preserve it exactly; never copy or touch the player's save.
    data["start_online"] = False
    data.setdefault("natives", []).append({"path": host_path.as_posix(), "load_early": False})
    return tomli_w.dumps(data).encode("utf-8")


def install_probe(bundle, base_profile, destination, *, inventory_results=False, lineage_results=False, lifecycle_results=False, continuous_events=False, effect_results=False, check_closed=require_game_closed):
    bundle, base_profile, destination = map(lambda p: Path(p).resolve(), (bundle, base_profile, destination))
    check_closed()
    if destination.exists():
        raise FileExistsError("目标目录必须是尚不存在的新目录：" + str(destination))
    if not destination.parent.is_dir():
        raise FileNotFoundError(destination.parent)
    original = base_profile.read_bytes()
    if sum(bool(value) for value in (inventory_results, lineage_results, lifecycle_results, continuous_events, effect_results)) > 1:
        raise ValueError("请只选择一种采集配置。")
    continuous_enabled = continuous_events or effect_results
    lifecycle_enabled = lifecycle_results or continuous_enabled
    paired_enabled = lineage_results or lifecycle_enabled
    capture_enabled = inventory_results or paired_enabled
    host = bundle / ("effect-host" if effect_results else "event-host" if continuous_events else "probe-host-lifecycle" if lifecycle_results else "probe-host-lineage" if lineage_results else "probe-host-inventory" if inventory_results else "probe-host")
    files = ("nightembers_runtime_gate.dll", "bootstrap.bin", "native-profile.json", "scheduler-profile.json", "host-stage.json")
    if capture_enabled:
        files += ("capture-profile.bin", "capture-profile.json")
    if paired_enabled:
        files += ("lineage-profile.bin", "lineage-profile.json", "capture.py")
    if lifecycle_enabled:
        files += ("lifecycle-profile.bin", "lifecycle-profile.json")
    if effect_results:
        files += ("effect-profile.bin", "effect-profile.json")
    for name in files:
        if not (host / name).is_file():
            raise FileNotFoundError(host / name)
    stage = json.loads((host / "host-stage.json").read_text(encoding="utf-8"))
    phase_probe = stage.get("phase_probe")
    if (type(phase_probe) is not bool or (continuous_enabled and not phase_probe)
            or (paired_enabled and not continuous_enabled and phase_probe)):
        raise ValueError("采样配置的 phase 模式不匹配。")
    bootstrap = (host / "bootstrap.bin").read_bytes()
    abi = 3 if effect_results else 2 if continuous_events else 1
    if len(bootstrap) != 176 or struct.unpack_from("<3I", bootstrap) != (0x4E524253, abi, int(phase_probe)):
        raise ValueError("探针配置不匹配，拒绝安装。")
    seconds = struct.unpack_from("<I", bootstrap, 12)[0]
    if continuous_enabled:
        if (seconds != 0xFFFFFFFF or stage.get('continuous_events') is not True
                or stage.get('bootstrap_abi') != abi or stage.get('capture_seconds') is not None):
            raise ValueError('常驻事件配置与原生声明不一致。')
    elif (capture_enabled and not 1 <= seconds <= 900) or (not capture_enabled and seconds != 0):
        raise ValueError("调用结果捕获必须显式选择 --inventory-results、--lineage-results 或 --lifecycle-results，且时长为 1～900 秒。")
    if stage.get("game_effects_enabled") is not False:
        raise ValueError("采样配置的效果开关或 phase 模式不匹配。")
    reported_seconds = None if continuous_enabled else seconds
    if stage.get('effect_results', False) is not effect_results or stage.get('require_effects', False) is not effect_results:
        raise ValueError('效果采集必须显式选择，且声明与配置一致。')
    if stage.get("inventory_results", False) is not capture_enabled or stage.get("capture_seconds", 0) != reported_seconds:
        raise ValueError("调用结果捕获的声明与配置不一致。")
    if stage.get("lineage_results", False) is not paired_enabled:
        raise ValueError("领取强化采集必须显式选择，且声明与配置一致。")
    if stage.get("lifecycle_results", False) is not lifecycle_enabled:
        raise ValueError("开局续局采集必须显式选择，且声明与配置一致。")
    if capture_enabled:
        capture = (host / "capture-profile.bin").read_bytes()
        if len(capture) != 64 or struct.unpack_from("<I", capture)[0] != 1:
            raise ValueError("调用结果捕获的原生配置不匹配。")
    if paired_enabled:
        lineage = (host / "lineage-profile.bin").read_bytes()
        if (len(lineage) != 512 or struct.unpack_from("<2I", lineage) != (0x4E524C47, 1)
                or stage.get("runtime_semantic_events_enabled") is not False):
            raise ValueError("领取强化采集的原生配置不匹配或启用了玩法事件。")
        sources = stage.get("recorder_sources")
        if not isinstance(sources, list) or not sources:
            raise ValueError("领取强化读取器清单缺失。")
        for name in sources:
            source = within(host / "app", name)
            if source.suffix != ".py" or not source.is_file():
                raise ValueError("领取强化读取器文件缺失或类型不符。")
            files += ("app/" + source.relative_to(host / "app").as_posix(),)
    if lifecycle_enabled:
        lifecycle = (host / "lifecycle-profile.bin").read_bytes()
        sites, profile_bytes = (11, 1088) if effect_results else (7, 704)
        if (len(lifecycle) != 704 or struct.unpack_from("<2I", lifecycle) != (0x4E524C47, 2)
                or stage.get("lineage_sites") != sites or stage.get("lineage_profile_bytes") != profile_bytes):
            raise ValueError("开局续局采集的七站点原生配置不匹配。")
    if effect_results:
        effect = (host / 'effect-profile.bin').read_bytes()
        if len(effect) != 1088 or struct.unpack_from('<2I', effect) != (0x4E524C47, 3):
            raise ValueError('效果采集的十一站点原生配置不匹配。')
    content = derived_profile(original, base_profile.parent, destination / "host/nightembers_runtime_gate.dll")
    staging = destination.with_name(destination.name + ".pending-" + uuid.uuid4().hex)
    created = []; created_stage = False
    try:
        staging.mkdir(); created_stage = True; (staging / "host").mkdir()
        for name in files:
            target = staging / "host" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            created.append(target); shutil.copy2(host / name, target)
        for name, payload in (("Nightembers-Probe.me3", content), ("original-profile.snapshot", original)):
            target = staging / name; created.append(target); target.write_bytes(payload)
        receipt = {"v": 1, "kind": "event-source" if continuous_enabled else "capture-probe", "destination": str(destination),
                   "base_profile": str(base_profile), "game_effects_enabled": False,
                   "inventory_results": capture_enabled, "lineage_results": paired_enabled,
                   "lifecycle_results": lifecycle_enabled, "capture_seconds": reported_seconds,
                   "continuous_events": continuous_enabled, "effect_results": effect_results,
                   "phase_probe": phase_probe,
                   "files": {p.relative_to(staging).as_posix(): digest(p) for p in created}}
        (staging / RECEIPT).write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        # The original is read-only. Abort if someone changed it during staging.
        if base_profile.read_bytes() != original:
            raise RuntimeError("原配置在安装期间发生变化，请重新执行。")
        staging.rename(destination)
    except BaseException as error:
        # Cleanup is best-effort: preserve the original disk/IO error even if a
        # locked partial file prevents deleting the staging directory.
        if created_stage:
            for target in [*reversed(created), staging / RECEIPT]:
                try:
                    if target.exists(): target.unlink()
                except OSError as cleanup_error:
                    error.add_note(f"暂存文件清理失败：{target}: {cleanup_error}")
            directories = {staging, staging / "host"}
            for target in created:
                directories.update(p for p in target.parents if p != staging and p.is_relative_to(staging))
            for directory in sorted(directories, key=lambda p: len(p.parts), reverse=True):
                try:
                    if directory.is_dir(): directory.rmdir()
                except OSError as cleanup_error:
                    error.add_note(f"暂存目录清理失败：{directory}: {cleanup_error}")
        raise
    return {"status": "event_source_installed" if continuous_enabled else "probe_installed", "profile": str(destination / "Nightembers-Probe.me3"),
            "receipt": str(destination / RECEIPT), "game_started": False, "game_effects_enabled": False,
            "inventory_results": capture_enabled, "lineage_results": paired_enabled,
            "lifecycle_results": lifecycle_enabled, "capture_seconds": reported_seconds,
            "continuous_events": continuous_enabled, "effect_results": effect_results}


def rollback(receipt_path, *, check_closed=require_game_closed):
    check_closed()
    receipt_path = Path(receipt_path).resolve()
    root = receipt_path.parent
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    if receipt.get("v") != 1 or receipt.get("kind") not in ("capture-probe", "event-source") or Path(receipt["destination"]).resolve() != root:
        raise ValueError("安装回执与目标目录不匹配。")
    files = []
    for relative, expected in receipt["files"].items():
        target = within(root, relative)
        if target.exists() and (not target.is_file() or digest(target) != expected):
            raise RuntimeError("文件在安装后已被修改，未回退任何内容：" + str(target))
        files.append(target)
    # Delete only recorded files. New logs or user files are intentionally kept.
    for target in files:
        if target.exists(): target.unlink()
    receipt_path.unlink()
    dirs = {parent for p in files for parent in p.parents if parent != root and parent.is_relative_to(root)}
    for directory in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
        if directory.is_dir() and not any(directory.iterdir()): directory.rmdir()
    empty = not any(root.iterdir())
    if empty: root.rmdir()
    return {"status": "probe_removed", "original_profile_unchanged": True, "extra_files_retained": not empty}
