"""PipeWire 2-stage Equalizer and AutoEq profile manager."""

import copy
import json
import math
import re
import subprocess
import urllib.error
import urllib.parse

from autoeq_client import (
    AUTOEQ_FILTER_RE,
    AUTOEQ_PARAM_RE,
    AUTOEQ_RESULTS_BASE,
    FILTER_TYPE_MAP,
    MAX_PROFILE_BYTES,
    _fetch_bounded_text,
    _sanitize_autoeq_filters,
)
from eq_preamp import compute_auto_preamp_db
from fs_safety import atomic_write_text, read_bounded_text, run_c_cmd
from pw_eq_config import (
    AAC_MODE_RE,
    AAC_MODES,
    AAC_QUALITY_OPTIONS,
    ALIASES,
    CONF_PATH,
    EQ_PRESETS,
    EQ_STATE_PATH,
    ISO_FREQS,
    LDAC_QUALITY_OPTIONS,
    PIPEWIRE_EQ_CONF,
    QUALITY_RE,
    VALID_MODES,
    VOLUME_SCOPE_TARGET_SINK,
    _apply_pipewire_eq_conf_and_restart_tx,
    _format_failure_with_rollback,
    _load_pw_dump,
    _rollback_pipewire_eq_conf,
    activate_eq_sink,
    find_bt_sink_name,
    find_eq_node_id,
    find_target_output_sink,
    get_sink_volume,
    pipewire_eq_lock,
    set_sink_volume,
)

__all__ = [
    "AAC_MODES",
    "AAC_MODE_RE",
    "AAC_QUALITY_OPTIONS",
    "ALIASES",
    "CONF_PATH",
    "EQ_PRESETS",
    "EQ_STATE_PATH",
    "ISO_FREQS",
    "LDAC_QUALITY_OPTIONS",
    "PIPEWIRE_EQ_CONF",
    "QUALITY_RE",
    "VALID_MODES",
    "VOLUME_SCOPE_TARGET_SINK",
    "_active_graphic_overlay",
    "_combine_with_autoeq",
    "_extract_overlay",
    "_load_pw_dump",
    "activate_eq_sink",
    "apply_autoeq",
    "apply_eq_live",
    "commit_eq_update",
    "find_bt_sink_name",
    "find_eq_node_id",
    "find_target_output_sink",
    "get_sink_volume",
    "load_eq_state",
    "pipewire_eq_lock",
    "save_eq_state",
    "set_sink_volume",
]


def _default_eq_state() -> dict:
    return {
        "enabled": False,
        "preset": "Flat",
        "autoeq": "",
        "autoeqActive": False,
        "autoeqAutoPaused": False,
        "bands": [0.0] * 10,
        "customBands": [0.0] * 10,
        "autoeqBands": [0.0] * 10,
        "autoeqBaseBands": [0.0] * 10,
        "autoeqFilters": [],
        "preampEnabled": True,
        "preampDb": 0.0,
        "volumeScope": VOLUME_SCOPE_TARGET_SINK,
        "lastAudioMode": "",
        "btVolume": -1,
        "systemVolume": -1,
    }


def _coerce_band_list(raw: object) -> list[float]:
    if not isinstance(raw, list):
        return [0.0] * 10
    out: list[float] = []
    for item in raw[:10]:
        val = float(item)
        if not math.isfinite(val):
            val = 0.0
        out.append(max(-15.0, min(15.0, val)))
    while len(out) < 10:
        out.append(0.0)
    return out


def _coerce_volume(raw: object) -> int:
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return -1
    return val if -1 <= val <= 150 else -1


def load_eq_state() -> dict:
    default = _default_eq_state()
    try:
        raw_txt = read_bounded_text(EQ_STATE_PATH, max_bytes=131072)
    except OSError:
        return default
    if raw_txt is None:
        return default
    try:
        data = json.loads(raw_txt)
        if not isinstance(data, dict):
            return default
        has_target_scope = data.get("volumeScope") == VOLUME_SCOPE_TARGET_SINK
        raw_filters = data.get("autoeqFilters", [])
        sanitized_filters = _sanitize_autoeq_filters(raw_filters if isinstance(raw_filters, list) else [])
        last_mode = str(data.get("lastAudioMode", "")) if has_target_scope else ""
        if last_mode not in ("", "bt", "system"):
            last_mode = ""
        state = {
            "enabled": bool(data.get("enabled", False)),
            "preset": str(data.get("preset", "Custom"))[:32],
            "autoeq": str(data.get("autoeq", ""))[:128],
            "autoeqActive": bool(data.get("autoeqActive", data.get("preset") == "AutoEq")) and bool(sanitized_filters),
            "autoeqAutoPaused": bool(data.get("autoeqAutoPaused", False)) and bool(sanitized_filters),
            "bands": _coerce_band_list(data.get("bands")),
            "customBands": _coerce_band_list(data.get("customBands")),
            "autoeqBands": _coerce_band_list(data.get("autoeqBands")),
            "autoeqBaseBands": _coerce_band_list(data.get("autoeqBaseBands")),
            "autoeqFilters": sanitized_filters,
            "preampEnabled": bool(data.get("preampEnabled", True)),
            "volumeScope": VOLUME_SCOPE_TARGET_SINK,
            "lastAudioMode": last_mode,
            "btVolume": _coerce_volume(data.get("btVolume", -1)) if has_target_scope else -1,
            "systemVolume": _coerce_volume(data.get("systemVolume", -1)) if has_target_scope else -1,
        }
        state["preampDb"] = compute_auto_preamp_db(state)
        return state
    except (json.JSONDecodeError, ValueError, TypeError):
        return default


def save_eq_state(state: dict) -> None:
    atomic_write_text(EQ_STATE_PATH, json.dumps(state), mode=0o600, max_bytes=131072)


def _combine_with_autoeq(overlay: list[float], base: list[float]) -> list[float]:
    return [max(-15.0, min(15.0, round((base[i] + overlay[i]) * 2.0) / 2.0)) for i in range(10)]


def _extract_overlay(bands: list[float], base: list[float]) -> list[float]:
    return [max(-15.0, min(15.0, round((bands[i] - base[i]) * 2.0) / 2.0)) for i in range(10)]


def _active_graphic_overlay(state: dict) -> list[float]:
    if not state.get("enabled"):
        return [0.0] * 10
    if state.get("autoeqActive"):
        return _extract_overlay(state.get("bands", [0.0] * 10), state.get("autoeqBaseBands", [0.0] * 10))
    return list(state.get("bands", [0.0] * 10))


def apply_autoeq(rel_path: str, label: str = "", build_status_fn=None) -> dict:
    raw_path = rel_path.strip()
    if not raw_path or ".." in raw_path or "\\" in raw_path or "://" in raw_path or raw_path.startswith("/"):
        return (build_status_fn or (lambda **kw: kw))(ok=False, error="Invalid AutoEq path")
    clean_path = raw_path.lstrip("./")
    if not clean_path:
        return (build_status_fn or (lambda **kw: kw))(ok=False, error="Invalid AutoEq path")

    model_enc = clean_path.split("/")[-1]
    param_url = f"{AUTOEQ_RESULTS_BASE}{clean_path}/{model_enc}%20ParametricEQ.txt"
    fixed_url = f"{AUTOEQ_RESULTS_BASE}{clean_path}/{model_enc}%20FixedBandEQ.txt"

    raw_filters: list[dict] = []
    try:
        text = _fetch_bounded_text(param_url, MAX_PROFILE_BYTES)
        for m in AUTOEQ_PARAM_RE.finditer(text):
            raw_filters.append({
                "type": m.group(1),
                "freq": float(m.group(2)),
                "gain": float(m.group(3)),
                "q": float(m.group(4)),
            })
    except (OSError, urllib.error.URLError, ValueError):
        raw_filters = []
    filters = _sanitize_autoeq_filters(raw_filters)

    fixed_bands = [0.0] * 10
    try:
        text = _fetch_bounded_text(fixed_url, MAX_PROFILE_BYTES)
        freq_map: dict[int, float] = {}
        for m in AUTOEQ_FILTER_RE.finditer(text):
            freq_map[int(m.group(1))] = round(max(-15.0, min(15.0, float(m.group(2)))), 1)
        if len(freq_map) >= 5:
            fixed_bands = [freq_map.get(f, 0.0) for f in ISO_FREQS]
    except (OSError, urllib.error.URLError, ValueError):
        fixed_bands = [0.0] * 10

    if not filters and all(v == 0.0 for v in fixed_bands):
        return (build_status_fn or (lambda **kw: kw))(ok=False, error="AutoEq profile did not contain expected filters")

    bands = list(fixed_bands)
    base_bands = list(fixed_bands) if filters else [0.0] * 10

    lock_cm = pipewire_eq_lock()
    try:
        lock_cm.__enter__()
    except OSError as exc:
        return (build_status_fn or (lambda **kw: kw))(ok=False, error=f"Cannot acquire PipeWire EQ lock: {exc}")

    try:
        prev_state = load_eq_state()
        state = copy.deepcopy(prev_state)
        state["enabled"] = True
        state["preset"] = "Flat"
        state["autoeq"] = (label.strip() or urllib.parse.unquote(model_enc))[:128]
        state["autoeqActive"] = bool(filters)
        state["autoeqAutoPaused"] = False
        state["autoeqFilters"] = filters
        state["bands"] = bands
        state["autoeqBands"] = list(bands)
        state["autoeqBaseBands"] = base_bands
        tx_info = None
        if filters:
            existing_types: list[str] = []
            has_preamp = False
            try:
                conf_txt = read_bounded_text(PIPEWIRE_EQ_CONF, max_bytes=262144)
            except OSError as exc:
                return (build_status_fn or (lambda **kw: kw))(ok=False, error=f"Cannot read existing PipeWire EQ config: {exc}")
            if conf_txt is not None:
                existing_types = re.findall(r"name = aeq_\d+ label = (bq_\w+)", conf_txt)
                has_preamp = "name = eq_preamp" in conf_txt
            target_types = [FILTER_TYPE_MAP.get(f.get("type", "PK"), "bq_peaking") for f in filters]

            if existing_types[: len(target_types)] != target_types or not has_preamp:
                restart_ok, restart_err, tx_info = _apply_pipewire_eq_conf_and_restart_tx(filters, wait_for_bt=True)
                if not restart_ok:
                    return (build_status_fn or (lambda **kw: kw))(ok=False, error=restart_err)

        ok, err = _commit_eq_update_locked(prev_state, state, tx_info=tx_info)
        return (build_status_fn or (lambda **kw: kw))(ok=ok, error=err)
    finally:
        lock_cm.__exit__(None, None, None)


def apply_eq_live(state: dict, pw_nodes: list[dict] | None = None) -> tuple[bool, str]:
    lock_cm = pipewire_eq_lock()
    try:
        lock_cm.__enter__()
    except OSError as exc:
        return False, f"Cannot acquire PipeWire EQ lock: {exc}"
    try:
        return _apply_eq_live_locked(state, pw_nodes=pw_nodes)
    finally:
        lock_cm.__exit__(None, None, None)


def _apply_eq_live_locked(state: dict, pw_nodes: list[dict] | None = None) -> tuple[bool, str]:
    ok, err, _tx = _apply_eq_live_locked_tx(state, pw_nodes=pw_nodes)
    return ok, err


def _commit_eq_update_locked(
    prev_state: dict,
    next_state: dict,
    pw_nodes: list[dict] | None = None,
    tx_info: tuple[bool, bytes | None, bytes] | None = None,
) -> tuple[bool, str]:
    ok, err, live_tx = _apply_eq_live_locked_tx(next_state, pw_nodes=pw_nodes)
    if not ok:
        if tx_info is not None:
            rb_ok, rb_err = _rollback_pipewire_eq_conf(*tx_info)
            if rb_ok:
                _apply_eq_live_locked(copy.deepcopy(prev_state))
            return False, _format_failure_with_rollback(err, rb_ok, rb_err)
        return False, err

    effective_tx = tx_info if tx_info is not None else live_tx
    try:
        save_eq_state(next_state)
    except OSError as exc:
        base_err = f"Failed to save EQ state: {exc}"
        if effective_tx is not None:
            rb_ok, rb_err = _rollback_pipewire_eq_conf(*effective_tx)
            if rb_ok:
                live_rb_ok, live_rb_err = _apply_eq_live_locked(copy.deepcopy(prev_state))
                if not live_rb_ok:
                    return False, f"{base_err} (rolled back config, but live EQ restore failed: {live_rb_err})"
            return False, _format_failure_with_rollback(base_err, rb_ok, rb_err)
        live_rb_ok, live_rb_err = _apply_eq_live_locked(copy.deepcopy(prev_state))
        if live_rb_ok:
            return False, f"{base_err} (restored previous live EQ)"
        return False, f"{base_err} (live EQ restore also failed: {live_rb_err})"
    return True, ""


def commit_eq_update(
    prev_state: dict,
    next_state: dict,
    pw_nodes: list[dict] | None = None,
) -> tuple[bool, str]:
    lock_cm = pipewire_eq_lock()
    try:
        lock_cm.__enter__()
    except OSError as exc:
        return False, f"Cannot acquire PipeWire EQ lock: {exc}"
    try:
        return _commit_eq_update_locked(prev_state, next_state, pw_nodes=pw_nodes)
    finally:
        lock_cm.__exit__(None, None, None)


def _apply_eq_live_locked_tx(
    state: dict, pw_nodes: list[dict] | None = None
) -> tuple[bool, str, tuple[bool, bytes | None, bytes] | None]:
    node_id = find_eq_node_id(pw_nodes=pw_nodes)
    aeq_filters = _sanitize_autoeq_filters(state.get("autoeqFilters", []))
    conf_slots = len(aeq_filters)
    has_preamp_node = False
    conf_exists = False
    try:
        conf_text = read_bounded_text(PIPEWIRE_EQ_CONF, max_bytes=262144)
        if conf_text is not None:
            conf_exists = True
            conf_slots = max(conf_slots, len(re.findall(r"name = aeq_\d+", conf_text)))
            has_preamp_node = "name = eq_preamp" in conf_text
    except OSError as exc:
        return False, f"Invalid PipeWire EQ config: {exc}", None

    if not state.get("enabled") and not node_id:
        return True, "", None

    tx_info = None
    if not node_id or not conf_exists or (state.get("enabled") and not has_preamp_node):
        restart_ok, restart_err, tx_info = _apply_pipewire_eq_conf_and_restart_tx(aeq_filters, wait_for_bt=False)
        if not restart_ok:
            return False, restart_err, None
        node_id = find_eq_node_id()
        if not node_id:
            if tx_info is not None:
                rb_ok, rb_err = _rollback_pipewire_eq_conf(*tx_info)
                return False, _format_failure_with_rollback("BT EQ node not found after PipeWire restart", rb_ok, rb_err), None
            return False, "BT EQ node not found after PipeWire restart", None
        has_preamp_node = True
        conf_slots = max(conf_slots, 12)

    aeq_on = bool(state.get("enabled") and state.get("autoeqActive"))
    base_bands = state.get("autoeqBaseBands", [0.0] * 10) if aeq_on else ([0.0] * 10)
    gains = [round(state["bands"][i] - base_bands[i], 2) for i in range(10)] if state["enabled"] else ([0.0] * 10)
    pairs = [f'"eq_band_{i + 1}:Gain" {gains[i]}' for i in range(10)]

    preamp_db = compute_auto_preamp_db(state)
    state["preampDb"] = preamp_db

    if has_preamp_node:
        pairs.append(f'"eq_preamp:Mult" {10.0 ** (preamp_db / 20.0):.6f}')
    for idx in range(1, conf_slots + 1):
        if idx <= len(aeq_filters):
            f = aeq_filters[idx - 1]
            g = float(f.get("gain", 0.0)) if aeq_on else 0.0
            freq = float(f.get("freq", 1000.0))
            q_val = float(f.get("q", 1.0))
            pairs.append(f'"aeq_{idx}:Freq" {freq} "aeq_{idx}:Q" {q_val} "aeq_{idx}:Gain" {g}')
        else:
            pairs.append(f'"aeq_{idx}:Gain" 0.0')
    param_str = f"{{ params = [ {' '.join(pairs)} ] }}"
    try:
        res = run_c_cmd(["pw-cli", "set-param", node_id, "Props", param_str], timeout=3)
    except (OSError, subprocess.SubprocessError) as exc:
        base_err = f"pw-cli set-param failed: {exc}"
        if tx_info is not None:
            rb_ok, rb_err = _rollback_pipewire_eq_conf(*tx_info)
            return False, _format_failure_with_rollback(base_err, rb_ok, rb_err), None
        return False, base_err, None
    if res.returncode != 0:
        base_err = res.stderr.strip() or "pw-cli set-param failed"
        if tx_info is not None:
            rb_ok, rb_err = _rollback_pipewire_eq_conf(*tx_info)
            return False, _format_failure_with_rollback(base_err, rb_ok, rb_err), None
        return False, base_err, None

    if state["enabled"]:
        activate_eq_sink()
    else:
        target_sink = find_bt_sink_name()
        if not target_sink:
            try:
                s_res = run_c_cmd(["pactl", "list", "short", "sinks"], timeout=3)
                for line in s_res.stdout.splitlines():
                    parts = line.split("\t")
                    if len(parts) >= 2 and parts[1] != "effect_input.bt_eq" and "bluez_output." not in parts[1]:
                        target_sink = parts[1]
                        break
            except (OSError, subprocess.SubprocessError, ValueError):
                target_sink = ""
        if target_sink:
            try:
                run_c_cmd(["pactl", "set-default-sink", "--", target_sink], timeout=3)
            except (OSError, subprocess.SubprocessError):
                pass
    return True, "", tx_info
