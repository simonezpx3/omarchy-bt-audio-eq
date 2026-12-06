#!/usr/bin/env python3
"""CLI entrypoint for BT & Audio EQ Omarchy plugin."""

import copy
import json
import math
import re
import subprocess
import sys
from pathlib import Path

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from autoeq_client import search_autoeq
from bt_adapters import (
    card_to_mac,
    get_bt_adapters,
    get_bt_battery_telemetry,
    save_last_bt_device,
)
from bt_control import (
    set_adapter as _bt_set_adapter,
)
from bt_control import (
    set_adapter_power as _bt_set_adapter_power,
)
from bt_control import (
    set_codec as _bt_set_codec,
)
from bt_control import (
    set_quality as _bt_set_quality,
)
from eq_manager import (
    EQ_PRESETS,
    EQ_STATE_PATH,
    VALID_MODES,
    _active_graphic_overlay,
    _combine_with_autoeq,
    _extract_overlay,
    _load_pw_dump,
    activate_eq_sink,
    commit_eq_update,
    find_eq_node_id,
    find_target_output_sink,
    get_sink_volume,
    load_eq_state,
    pipewire_eq_lock,
    save_eq_state,
    set_sink_volume,
)
from eq_manager import apply_autoeq as _eq_apply_autoeq
from fs_safety import run_c_cmd
from pw_telemetry import (
    _format_rate_label,
    get_bt_device_info,
    get_pw_top_telemetry,
    get_quality_spec,
    get_sink_supported_rates,
    get_sink_telemetry,
    get_system_rate_info,
    get_usb_power_telemetry,
    read_aac_mode,
    read_quality,
)
from pw_telemetry import set_sample_rate as _pw_set_sample_rate


def _sync_status_fn(ok: bool = True, error: str = "") -> dict:
    return build_status(ok=ok, error=error, allow_sync=True)


def set_codec(target_profile: str) -> dict:
    return _bt_set_codec(target_profile, _sync_status_fn)


def set_quality(target: str) -> dict:
    return _bt_set_quality(target, _sync_status_fn)


def set_adapter(target_hci: str) -> dict:
    return _bt_set_adapter(target_hci, _sync_status_fn)


def set_adapter_power(target_hci: str, state: str) -> dict:
    return _bt_set_adapter_power(target_hci, state, _sync_status_fn)


def apply_autoeq(rel_path: str, label: str = "") -> dict:
    return _eq_apply_autoeq(rel_path, label, build_status_fn=_sync_status_fn)


def set_sample_rate(hz_str: str) -> dict:
    return _pw_set_sample_rate(hz_str, build_status_fn=_sync_status_fn)


def _sync_eq_and_volume_locked(
    eq_state: dict,
    bt_connected: bool,
    pw_nodes: list[dict],
) -> dict:
    if not bt_connected and eq_state.get("autoeqActive") and not eq_state.get("autoeqAutoPaused"):
        candidate = copy.deepcopy(eq_state)
        overlay = _extract_overlay(candidate.get("bands", [0.0] * 10), candidate.get("autoeqBaseBands", [0.0] * 10))
        candidate["autoeqAutoPaused"] = True
        candidate["autoeqActive"] = False
        candidate["bands"] = overlay
        live_ok, _ = commit_eq_update(eq_state, candidate, pw_nodes=pw_nodes)
        if live_ok:
            eq_state = candidate
    elif bt_connected and eq_state.get("autoeqAutoPaused") and eq_state.get("autoeqFilters"):
        candidate = copy.deepcopy(eq_state)
        overlay = _active_graphic_overlay(candidate)
        candidate["autoeqAutoPaused"] = False
        candidate["autoeqActive"] = True
        candidate["bands"] = _combine_with_autoeq(overlay, candidate.get("autoeqBaseBands", [0.0] * 10))
        candidate["autoeqBands"] = list(candidate["bands"])
        live_ok, _ = commit_eq_update(eq_state, candidate, pw_nodes=pw_nodes)
        if live_ok:
            eq_state = candidate
    elif bt_connected and eq_state.get("enabled"):
        try:
            ds = run_c_cmd(["pactl", "get-default-sink"], timeout=2)
            if ds.returncode == 0 and ds.stdout.strip() != "effect_input.bt_eq" and find_eq_node_id(pw_nodes=pw_nodes):
                activate_eq_sink()
        except (OSError, subprocess.SubprocessError):
            pass

    current_mode = "bt" if bt_connected else "system"
    target_sink = find_target_output_sink(bt_connected, pw_nodes=pw_nodes) if eq_state.get("enabled") else ""
    if eq_state.get("enabled") and target_sink:
        prev_mode = eq_state.get("lastAudioMode", "")
        cur_vol = get_sink_volume(target_sink)
        vol_candidate = copy.deepcopy(eq_state)
        dirty = False
        if prev_mode and prev_mode != current_mode:
            prev_sink = find_target_output_sink(prev_mode == "bt", pw_nodes=pw_nodes)
            if prev_sink and prev_sink != target_sink:
                prev_vol = get_sink_volume(prev_sink)
                if prev_vol >= 0:
                    vol_candidate[f"{prev_mode}Volume"] = prev_vol
            target_vol = int(vol_candidate.get(f"{current_mode}Volume", -1))
            if target_vol >= 0:
                set_sink_volume(target_vol, target_sink)
            elif cur_vol >= 0:
                vol_candidate[f"{current_mode}Volume"] = cur_vol
            vol_candidate["lastAudioMode"] = current_mode
            dirty = True
        elif cur_vol >= 0:
            vol_key = f"{current_mode}Volume"
            if vol_candidate.get("lastAudioMode") != current_mode or vol_candidate.get(vol_key) != cur_vol:
                vol_candidate["lastAudioMode"] = current_mode
                vol_candidate[vol_key] = cur_vol
                dirty = True
        if dirty:
            try:
                save_eq_state(vol_candidate)
                eq_state = vol_candidate
            except OSError:
                pass
    return eq_state


def build_status(ok: bool = True, error: str = "", allow_sync: bool = False) -> dict:
    quality = read_quality()
    aac_mode = read_aac_mode()
    device, profile, hci, card, codecs = get_bt_device_info()
    active_mac = card_to_mac(card) if card else ""
    if allow_sync and active_mac and EQ_STATE_PATH.parent.exists():
        save_last_bt_device(active_mac, device)
    telemetry = {}
    telemetry.update(get_sink_telemetry())
    telemetry.update(get_pw_top_telemetry(telemetry.get("sinkName", "")))
    telemetry.update(get_usb_power_telemetry(hci))
    telemetry.update(get_bt_battery_telemetry(active_mac, hci=hci))
    active_codec = telemetry.get("codec") or next((c["label"] for c in codecs if c.get("active")), "")
    bt_connected = bool(device) and not active_codec.upper().startswith("PCM")

    pw_nodes: list[dict] = []
    if allow_sync and EQ_STATE_PATH.exists():
        lock_cm = pipewire_eq_lock()
        try:
            lock_cm.__enter__()
        except OSError:
            lock_cm = None
        if lock_cm is not None:
            try:
                pw_nodes = _load_pw_dump()
                eq_state = load_eq_state()
                eq_state = _sync_eq_and_volume_locked(eq_state, bt_connected, pw_nodes)
            finally:
                lock_cm.__exit__(None, None, None)
        else:
            pw_nodes = _load_pw_dump()
            eq_state = load_eq_state()
    else:
        pw_nodes = _load_pw_dump()
        eq_state = load_eq_state()

    qspec = get_quality_spec(active_codec)
    force_rate, clock_rate = get_system_rate_info()
    supported_rates = get_sink_supported_rates(active_codec, pw_nodes=pw_nodes)
    hz_m = re.search(r"(\d+)\s*Hz", telemetry.get("sample", ""))
    sample_hz = int(hz_m.group(1)) if hz_m else 0
    if active_codec.upper().startswith("PCM") and force_rate > 0:
        active_rate = force_rate
    else:
        active_rate = telemetry.get("rate") or sample_hz or (force_rate if force_rate > 0 else clock_rate)
    return {
        "ok": ok,
        "quality": qspec["key"] if qspec["configurable"] else quality,
        "ldacQuality": quality,
        "aacMode": aac_mode,
        "label": qspec["label"] if qspec["configurable"] else VALID_MODES.get(quality, quality.upper()),
        "qualityConfigurable": qspec["configurable"],
        "qualityOptions": qspec["options"],
        "qualityNote": qspec["note"],
        "rateOptions": [{"hz": r, "label": _format_rate_label(r)} for r in supported_rates],
        "activeRate": active_rate,
        "forceRate": force_rate,
        "device": device,
        "profile": profile,
        "card": card,
        "adapters": get_bt_adapters(active_hci=hci, active_card=card),
        "codecs": codecs,
        "telemetry": telemetry,
        "eq": eq_state,
        "error": error,
    }


def _strip_ddash(seq: list[str]) -> list[str]:
    return seq[1:] if seq and seq[0] == "--" else seq


def _try_eq_lock():
    lock_cm = pipewire_eq_lock()
    try:
        lock_cm.__enter__()
    except OSError as exc:
        print(json.dumps(build_status(ok=False, error=f"Cannot acquire PipeWire EQ lock: {exc}")))
        return None
    return lock_cm


def _save_custom_eq_locked() -> tuple[bool, str]:
    state = load_eq_state()
    state["customBands"] = _active_graphic_overlay(state)
    state["preset"] = "Custom"
    try:
        save_eq_state(state)
    except OSError as exc:
        return False, f"Failed to save EQ state: {exc}"
    return True, ""


def _reset_custom_eq_locked() -> tuple[bool, str]:
    prev_state = load_eq_state()
    state = copy.deepcopy(prev_state)
    state["customBands"] = [0.0] * 10
    if state.get("preset") == "Custom":
        base = state.get("autoeqBaseBands", [0.0] * 10)
        state["bands"] = list(base) if state.get("autoeqActive") else ([0.0] * 10)
        if state.get("autoeqActive"):
            state["autoeqBands"] = list(state["bands"])
        return commit_eq_update(prev_state, state)
    try:
        save_eq_state(state)
    except OSError as exc:
        return False, f"Failed to save EQ state: {exc}"
    return True, ""


def _parse_band_args(rest: list[str]) -> tuple[int, float] | None:
    try:
        idx = int(rest[0])
        val = float(rest[1])
    except ValueError:
        print(json.dumps(build_status(ok=False, error="Invalid band index or value")))
        return None
    if not math.isfinite(val):
        print(json.dumps(build_status(ok=False, error="Band value must be finite")))
        return None
    if idx < 0 or idx > 9:
        print(json.dumps(build_status(ok=False, error="Band index must be 0..9")))
        return None
    return idx, val


def main() -> int:
    args = sys.argv[1:]
    if not args or args[0] == "get":
        print(json.dumps(build_status(allow_sync=False)))
        return 0
    if args[0] == "sync":
        print(json.dumps(build_status(allow_sync=True)))
        return 0

    cmd = args[0]
    rest = _strip_ddash(args[1:])

    if cmd == "set" and rest:
        status = set_quality(rest[0])
        print(json.dumps(status))
        return 0 if status["ok"] else 1
    if cmd == "codec-set" and rest:
        status = set_codec(rest[0])
        print(json.dumps(status))
        return 0 if status["ok"] else 1
    if cmd == "rate-set" and rest:
        status = set_sample_rate(rest[0])
        print(json.dumps(status))
        return 0 if status["ok"] else 1
    if cmd == "adapter-set" and rest:
        status = set_adapter(rest[0])
        print(json.dumps(status))
        return 0 if status["ok"] else 1
    if cmd == "adapter-power" and len(rest) >= 2:
        status = set_adapter_power(rest[0], rest[1])
        print(json.dumps(status))
        return 0 if status["ok"] else 1
    if cmd == "autoeq-search" and rest:
        res = search_autoeq(" ".join(rest))
        print(json.dumps(res))
        return 0 if res["ok"] else 1
    if cmd == "autoeq-apply" and rest:
        label = rest[1] if len(rest) >= 2 else ""
        status = apply_autoeq(rest[0], label)
        print(json.dumps(status))
        return 0 if status["ok"] else 1
    if cmd == "eq-toggle":
        lock_cm = _try_eq_lock()
        if lock_cm is None:
            return 1
        try:
            prev_state = load_eq_state()
            state = copy.deepcopy(prev_state)
            state["enabled"] = not state["enabled"]
            ok, err = commit_eq_update(prev_state, state)
        finally:
            lock_cm.__exit__(None, None, None)
        print(json.dumps(_sync_status_fn(ok=ok, error=err)))
        return 0 if ok else 1
    if cmd == "eq-preset" and rest:
        name = rest[0]
        lock_cm = _try_eq_lock()
        if lock_cm is None:
            return 1
        try:
            prev_state = load_eq_state()
            state = copy.deepcopy(prev_state)
            base = state.get("autoeqBaseBands", [0.0] * 10)
            if name == "Custom":
                overlay = list(state.get("customBands", [0.0] * 10))
                state["enabled"] = True
                state["preset"] = "Custom"
                state["bands"] = _combine_with_autoeq(overlay, base) if state.get("autoeqActive") else overlay
            elif name == "AutoEq":
                state["enabled"] = True
                state["preset"] = "AutoEq"
                state["autoeqActive"] = bool(state.get("autoeqFilters"))
                state["bands"] = list(state.get("autoeqBands", [0.0] * 10))
            elif name in EQ_PRESETS:
                overlay = list(EQ_PRESETS[name])
                state["enabled"] = True
                state["preset"] = name
                state["bands"] = _combine_with_autoeq(overlay, base) if state.get("autoeqActive") else overlay
            else:
                print(json.dumps(build_status(ok=False, error=f"Unknown preset: {name}")))
                return 1
            ok, err = commit_eq_update(prev_state, state)
        finally:
            lock_cm.__exit__(None, None, None)
        print(json.dumps(_sync_status_fn(ok=ok, error=err)))
        return 0 if ok else 1
    if cmd == "autoeq-toggle":
        lock_cm = _try_eq_lock()
        if lock_cm is None:
            return 1
        try:
            prev_state = load_eq_state()
            state = copy.deepcopy(prev_state)
            base = state.get("autoeqBaseBands", [0.0] * 10)
            if state.get("autoeqActive"):
                overlay = _extract_overlay(state.get("bands", [0.0] * 10), base)
                state["autoeqActive"] = False
                state["bands"] = overlay
                if state.get("preset") == "AutoEq":
                    state["preset"] = "Flat" if all(abs(x) < 0.05 for x in overlay) else "Custom"
            else:
                if not state.get("autoeqFilters"):
                    print(json.dumps(build_status(ok=False, error="No AutoEq profile selected")))
                    return 1
                overlay = _active_graphic_overlay(state)
                state["enabled"] = True
                state["autoeqActive"] = True
                state["bands"] = _combine_with_autoeq(overlay, base)
                state["autoeqBands"] = list(state["bands"])
                if not state.get("preset") or state.get("preset") == "Flat":
                    state["preset"] = "Flat"
            ok, err = commit_eq_update(prev_state, state)
        finally:
            lock_cm.__exit__(None, None, None)
        print(json.dumps(_sync_status_fn(ok=ok, error=err)))
        return 0 if ok else 1
    if cmd == "preamp-toggle":
        lock_cm = _try_eq_lock()
        if lock_cm is None:
            return 1
        try:
            prev_state = load_eq_state()
            state = copy.deepcopy(prev_state)
            state["preampEnabled"] = not bool(state.get("preampEnabled", True))
            ok, err = commit_eq_update(prev_state, state)
        finally:
            lock_cm.__exit__(None, None, None)
        print(json.dumps(_sync_status_fn(ok=ok, error=err)))
        return 0 if ok else 1
    if cmd == "eq-save-custom":
        lock_cm = _try_eq_lock()
        if lock_cm is None:
            return 1
        try:
            ok, err = _save_custom_eq_locked()
        finally:
            lock_cm.__exit__(None, None, None)
        print(json.dumps(_sync_status_fn(ok=ok, error=err)))
        return 0 if ok else 1
    if cmd == "eq-reset-custom":
        lock_cm = _try_eq_lock()
        if lock_cm is None:
            return 1
        try:
            ok, err = _reset_custom_eq_locked()
        finally:
            lock_cm.__exit__(None, None, None)
        print(json.dumps(_sync_status_fn(ok=ok, error=err)))
        return 0 if ok else 1
    if cmd in ("eq-set", "eq-band") and len(rest) >= 2:
        parsed = _parse_band_args(rest)
        if parsed is None:
            return 1
        idx, val = parsed
        lock_cm = _try_eq_lock()
        if lock_cm is None:
            return 1
        try:
            prev_state = load_eq_state()
            state = copy.deepcopy(prev_state)
            state["enabled"] = True
            new_val = val if cmd == "eq-set" else state["bands"][idx] + val
            state["bands"][idx] = max(-15.0, min(15.0, round(new_val * 2.0) / 2.0))
            state["preset"] = "Custom"
            state["customBands"] = _active_graphic_overlay(state)
            if state.get("autoeqActive"):
                state["autoeqBands"] = list(state["bands"])
            ok, err = commit_eq_update(prev_state, state)
        finally:
            lock_cm.__exit__(None, None, None)
        print(json.dumps(_sync_status_fn(ok=ok, error=err)))
        return 0 if ok else 1

    print(
        json.dumps(
            build_status(
                ok=False,
                error=(
                    "Usage: bt_ldac_quality.py [get|sync|set <mode>|codec-set <prof>|rate-set <hz>|"
                    "adapter-set <hci>|adapter-power <hci> <on|off>|eq-toggle|eq-preset <name>|"
                    "eq-set <0..9> <db>|eq-band <0..9> <delta>|eq-reset-custom|"
                    "autoeq-search <q>|autoeq-apply <path>|autoeq-toggle|preamp-toggle]"
                ),
            )
        )
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
