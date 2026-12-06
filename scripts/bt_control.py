"""Bluetooth codec, LDAC/AAC WirePlumber quality, and BlueZ adapter mutation handlers."""

import re
import subprocess
import time

from bt_adapters import (
    card_to_mac,
    first_paired_device_on_adapter,
    get_bt_adapters,
    is_mac,
    load_last_bt_device,
)
from fs_safety import (
    atomic_write_bytes,
    read_bounded_bytes,
    read_bounded_text,
    run_c_cmd,
    unlink_non_symlink,
)
from pw_eq_config import (
    AAC_MODE_RE,
    AAC_MODES,
    ALIASES,
    CONF_PATH,
    VALID_MODES,
    pipewire_eq_lock,
)
from pw_telemetry import get_bt_device_info


def set_codec(target_profile: str, build_status_fn) -> dict:
    prof = target_profile.strip()
    if not re.fullmatch(r"a2dp-sink[A-Za-z0-9._:-]*", prof):
        return build_status_fn(ok=False, error=f"Unsupported codec profile: {target_profile}")
    _, _, _, card, _ = get_bt_device_info()
    if not card:
        return build_status_fn(ok=False, error="No Bluetooth audio card connected")
    try:
        res = run_c_cmd(["pactl", "set-card-profile", "--", card, prof], timeout=5)
    except (OSError, subprocess.SubprocessError) as exc:
        return build_status_fn(ok=False, error=f"Failed to switch codec: {exc}")
    if res.returncode != 0:
        return build_status_fn(ok=False, error=res.stderr.strip() or "Failed to switch codec")
    time.sleep(0.3)
    return build_status_fn(ok=True)


def _upsert_wireplumber_prop(prop_name: str, prop_regex: re.Pattern, value_literal: str) -> bytes:
    text = read_bounded_text(CONF_PATH, max_bytes=65536)
    if text is not None:
        if prop_regex.search(text):
            updated = prop_regex.sub(rf"\g<1>{value_literal}", text)
        else:
            line = f"  {prop_name} = {value_literal}"
            if "monitor.bluez.properties = {" in text:
                updated = text.replace(
                    "monitor.bluez.properties = {",
                    f"monitor.bluez.properties = {{\n{line}",
                    1,
                )
            else:
                updated = text + f"\nmonitor.bluez.properties = {{\n{line}\n}}\n"
            if "update-props = {" in updated:
                updated = updated.replace(
                    "update-props = {",
                    f"update-props = {{\n        {prop_name} = {value_literal}",
                    1,
                )
    else:
        updated = (
            "# WirePlumber 0.5 Bluetooth A2DP Codec Quality Tuning\n"
            f"monitor.bluez.properties = {{\n  {prop_name} = {value_literal}\n}}\n\n"
            "monitor.bluez.rules = [\n"
            "  {\n"
            "    matches = [\n"
            "      {\n"
            '        node.name = "~bluez_output.*"\n'
            "      }\n"
            "    ]\n"
            "    actions = {\n"
            "      update-props = {\n"
            f"        {prop_name} = {value_literal}\n"
            "      }\n"
            "    }\n"
            "  }\n"
            "]\n"
        )

    encoded = updated.encode("utf-8")
    atomic_write_bytes(CONF_PATH, encoded, mode=0o600, max_bytes=65536)
    return encoded


def _rollback_wireplumber_conf(had_prev: bool, prev_bytes: bytes | None, expected_written: bytes) -> tuple[bool, str]:
    try:
        current = read_bounded_bytes(CONF_PATH, max_bytes=65536)
    except OSError as exc:
        return False, f"rollback aborted: {exc}"
    if current != expected_written:
        return False, "rollback aborted: config was modified externally"
    try:
        if had_prev:
            if prev_bytes is None:
                return False, "rollback aborted: missing backup bytes"
            atomic_write_bytes(CONF_PATH, prev_bytes, mode=0o600, max_bytes=65536)
        else:
            unlink_non_symlink(CONF_PATH)
    except OSError as exc:
        return False, f"rollback failed: {exc}"
    try:
        res = run_c_cmd(["systemctl", "--user", "restart", "wireplumber"], timeout=10)
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip() or f"exit {res.returncode}"
            return False, f"config restored, but wireplumber recovery restart failed: {detail}"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"config restored, but wireplumber recovery restart failed: {exc}"
    return True, ""


def set_quality(target: str, build_status_fn) -> dict:
    raw = target.strip().lower()
    mode = ALIASES.get(raw, raw)
    if mode in VALID_MODES:
        prop_args = ("bluez5.a2dp.ldac.quality", re.compile(r'(bluez5\.a2dp\.ldac\.quality\s*=\s*)"[^"]+"'), f'"{mode}"')
    elif mode in AAC_MODES:
        prop_args = ("bluez5.a2dp.aac.bitratemode", AAC_MODE_RE, mode)
    else:
        return build_status_fn(ok=False, error=f"Unsupported quality mode: {target}")

    lock_cm = pipewire_eq_lock()
    try:
        lock_cm.__enter__()
    except OSError as exc:
        return build_status_fn(ok=False, error=f"Cannot acquire lock: {exc}")

    try:
        try:
            prev_bytes = read_bounded_bytes(CONF_PATH, max_bytes=65536)
        except OSError as exc:
            return build_status_fn(ok=False, error=f"Cannot read existing WirePlumber config: {exc}")
        had_prev = prev_bytes is not None

        try:
            written_bytes = _upsert_wireplumber_prop(*prop_args)
        except OSError as exc:
            return build_status_fn(ok=False, error=f"Failed to write WirePlumber config: {exc}")

        try:
            res = run_c_cmd(["systemctl", "--user", "restart", "wireplumber"], timeout=10)
        except (OSError, subprocess.SubprocessError) as exc:
            rb_ok, rb_err = _rollback_wireplumber_conf(had_prev, prev_bytes, written_bytes)
            detail = "rolled back config" if rb_ok else rb_err
            return build_status_fn(ok=False, error=f"Failed to restart wireplumber: {exc}; {detail}")
        if res.returncode != 0:
            err = res.stderr.strip() or "Failed to restart wireplumber"
            rb_ok, rb_err = _rollback_wireplumber_conf(had_prev, prev_bytes, written_bytes)
            detail = "rolled back config" if rb_ok else rb_err
            return build_status_fn(ok=False, error=f"{err}; {detail}")
    finally:
        lock_cm.__exit__(None, None, None)

    return build_status_fn(ok=True)


def set_adapter(target_hci: str, build_status_fn) -> dict:
    """Switch active Bluetooth audio device to target_hci adapter."""
    target_name = target_hci.strip().lower()
    if not re.match(r"^hci\d+$", target_name):
        return build_status_fn(ok=False, error=f"Invalid adapter: {target_hci}")

    device, _, active_hci, card, _ = get_bt_device_info()
    adapters = get_bt_adapters(active_hci=active_hci, active_card=card)
    target = next((a for a in adapters if a["hci"] == target_name), None)
    if not target:
        return build_status_fn(ok=False, error=f"Adapter {target_name} not found")
    if target["active"]:
        return build_status_fn(ok=True)

    last_dev = load_last_bt_device()
    dev_mac = card_to_mac(card) or last_dev.get("mac", "")
    dev_label = device or last_dev.get("name", "")
    if not dev_mac:
        dev_mac, paired_name = first_paired_device_on_adapter(target["address"])
        dev_label = dev_label or paired_name
    if not is_mac(dev_mac) or not is_mac(str(target.get("address", ""))):
        return build_status_fn(ok=False, error="No valid Bluetooth audio device found")
    if not target.get("paired"):
        label = dev_label or dev_mac
        return build_status_fn(ok=False, error=f"{label} is not paired on {target_name}")

    current = next((a for a in adapters if a["hci"] == active_hci), None)
    try:
        if current and active_hci and is_mac(str(current.get("address", ""))):
            run_c_cmd(
                ["bluetoothctl"],
                input_text=f"select {current['address']}\ndisconnect {dev_mac}\nquit\n",
                timeout=8,
            )
            for _ in range(6):
                time.sleep(0.25)
                if not get_bt_device_info()[2]:
                    break
        run_c_cmd(
            ["bluetoothctl"],
            input_text=f"select {target['address']}\npower on\nconnect {dev_mac}\nquit\n",
            timeout=12,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return build_status_fn(ok=False, error=f"Adapter switch failed: {exc}")

    for _ in range(10):
        _, new_profile, new_hci, new_card, _ = get_bt_device_info()
        if new_hci == target_name:
            if new_card and (not new_profile or new_profile == "off"):
                try:
                    run_c_cmd(["pactl", "set-card-profile", "--", new_card, "a2dp-sink"], timeout=5)
                except (OSError, subprocess.SubprocessError):
                    pass
            return build_status_fn(ok=True)
        time.sleep(0.3)

    return build_status_fn(ok=False, error=f"Failed to connect {device or dev_mac} on {target_name}")


def set_adapter_power(target_hci: str, state: str, build_status_fn) -> dict:
    """Power Bluetooth adapter target_hci on or off via BlueZ D-Bus."""
    target_name = target_hci.strip().lower()
    if not re.match(r"^hci\d+$", target_name):
        return build_status_fn(ok=False, error=f"Invalid adapter: {target_hci}")

    norm = state.strip().lower()
    if norm in ("on", "true", "1"):
        val = "true"
    elif norm in ("off", "false", "0"):
        val = "false"
    else:
        return build_status_fn(ok=False, error=f"Invalid power state: {state}")

    try:
        res = run_c_cmd(
            [
                "busctl",
                "set-property",
                "org.bluez",
                f"/org/bluez/{target_name}",
                "org.bluez.Adapter1",
                "Powered",
                "b",
                val,
            ],
            timeout=3,
        )
        if res.returncode != 0:
            err = res.stderr.strip() or f"Failed to set {target_name} power {norm}"
            return build_status_fn(ok=False, error=err)
    except (OSError, subprocess.SubprocessError) as exc:
        return build_status_fn(ok=False, error=f"Adapter power failed: {exc}")

    time.sleep(0.25)
    return build_status_fn(ok=True)
