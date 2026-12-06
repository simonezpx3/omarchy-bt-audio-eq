"""PipeWire EQ configuration writer, transactional rollback, lock, and sink helpers."""

import fcntl
import json
import os
import re
import stat
import subprocess
import time
from contextlib import contextmanager

from autoeq_client import FILTER_TYPE_MAP, _sanitize_autoeq_filters
from fs_safety import (
    atomic_write_bytes,
    open_parent_dirfd,
    read_bounded_bytes,
    run_c_cmd,
    trusted_home,
    unlink_non_symlink,
)

_HOME = trusted_home()
CONF_PATH = _HOME / ".config/wireplumber/wireplumber.conf.d/50-bluez-ldac.conf"
PIPEWIRE_EQ_CONF = _HOME / ".config/pipewire/pipewire.conf.d/60-bt-eq.conf"
EQ_STATE_PATH = _HOME / ".local/state/simonez-btquality/eq_state.json"
PIPEWIRE_EQ_LOCK = EQ_STATE_PATH.parent / "pipewire-eq.lock"
ISO_FREQS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
VOLUME_SCOPE_TARGET_SINK = "target_sink"

VALID_MODES = {
    "hq": "HQ",
    "sq": "SQ",
    "mq": "MQ",
    "auto": "AUTO",
}
ALIASES = {
    "adaptive": "auto",
}
LDAC_QUALITY_OPTIONS = [
    {"key": "hq", "title": "HQ", "sub": "990k", "shortcut": "1"},
    {"key": "sq", "title": "SQ", "sub": "660k", "shortcut": "2"},
    {"key": "mq", "title": "MQ", "sub": "330k", "shortcut": "3"},
    {"key": "auto", "title": "Auto", "sub": "Adap", "shortcut": "4"},
]
AAC_MODES = {
    "0": {"title": "CBR", "sub": "Fixed"},
    "1": {"title": "VBR 1", "sub": "Low"},
    "2": {"title": "VBR 2", "sub": "Low+"},
    "3": {"title": "VBR 3", "sub": "Med"},
    "4": {"title": "VBR 4", "sub": "High"},
    "5": {"title": "VBR 5", "sub": "Max"},
}
AAC_QUALITY_OPTIONS = [
    {"key": "0", "title": "CBR", "sub": "Fixed", "shortcut": "1"},
    {"key": "1", "title": "VBR 1", "sub": "Low", "shortcut": "2"},
    {"key": "3", "title": "VBR 3", "sub": "Med", "shortcut": "3"},
    {"key": "5", "title": "VBR 5", "sub": "Max", "shortcut": "4"},
]
EQ_PRESETS = {
    "Flat": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    "Bass": [5.0, 4.5, 3.0, 1.5, 0.0, 0.0, 0.0, 0.5, 1.0, 1.0],
    "V-Shape": [4.5, 3.5, 1.5, -1.0, -2.0, -2.0, 0.5, 2.5, 4.0, 4.5],
    "Vocal": [-2.5, -2.0, -1.0, 0.0, 1.5, 3.0, 3.5, 2.5, 1.0, 0.0],
    "Warm": [2.5, 2.0, 1.5, 1.0, 0.5, 0.0, -0.5, -1.5, -2.0, -1.0],
    "Clarity": [-1.0, -0.5, 0.0, 0.0, 0.5, 1.5, 2.5, 3.5, 4.0, 3.5],
}
QUALITY_RE = re.compile(r'(bluez5\.a2dp\.ldac\.quality\s*=\s*")([^"]+)(")')
AAC_MODE_RE = re.compile(r"(bluez5\.a2dp\.aac\.bitratemode\s*=\s*)(\d+)")
_SINK_NAME_RE = re.compile(r"^[A-Za-z0-9._:@-]+$")

_EQ_LOCK_DEPTH = 0
_EQ_LOCK_FD: int | None = None


@contextmanager
def pipewire_eq_lock():
    """Reentrant exclusive flock across PipeWire EQ config, state, and live updates."""
    global _EQ_LOCK_DEPTH, _EQ_LOCK_FD
    if _EQ_LOCK_DEPTH == 0:
        dirfd, lock_name = open_parent_dirfd(PIPEWIRE_EQ_LOCK, create=True)
        try:
            lock_fd = os.open(
                lock_name,
                os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
                dir_fd=dirfd,
            )
        finally:
            os.close(dirfd)
        try:
            st = os.fstat(lock_fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
                raise PermissionError("Untrusted PipeWire EQ lock file")
            if st.st_mode & 0o077:
                os.fchmod(lock_fd, 0o600)
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
        except Exception:
            os.close(lock_fd)
            raise
        _EQ_LOCK_FD = lock_fd
    _EQ_LOCK_DEPTH += 1
    try:
        yield
    finally:
        _EQ_LOCK_DEPTH -= 1
        if _EQ_LOCK_DEPTH == 0 and _EQ_LOCK_FD is not None:
            fd = _EQ_LOCK_FD
            _EQ_LOCK_FD = None
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(fd)


def _load_pw_dump() -> list[dict]:
    try:
        res = run_c_cmd(["pw-dump"], timeout=3)
        if res.returncode == 0:
            data = json.loads(res.stdout)
            if isinstance(data, list):
                return data
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError):
        return []
    return []


def find_eq_node_id(pw_nodes: list[dict] | None = None) -> str:
    nodes = pw_nodes if pw_nodes is not None else _load_pw_dump()
    for obj in nodes:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        if props.get("node.name") == "effect_input.bt_eq":
            return str(obj.get("id", ""))
    return ""


def find_bt_sink_name() -> str:
    try:
        res = run_c_cmd(["pactl", "list", "short", "sinks"], timeout=3)
        for line in res.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and "bluez_output." in parts[1]:
                return parts[1]
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    return ""


def find_target_output_sink(bt_connected: bool, pw_nodes: list[dict] | None = None) -> str:
    """Return the active physical/BT target sink name for volume memory."""
    if bt_connected:
        return find_bt_sink_name()
    nodes = _load_pw_dump() if pw_nodes is None else pw_nodes
    for node in nodes:
        props = (node.get("info") or {}).get("props") or {}
        if props.get("media.class") != "Audio/Sink":
            continue
        name = str(props.get("node.name") or "")
        if name and name != "effect_input.bt_eq" and not name.startswith("bluez_output."):
            return name
    try:
        res = run_c_cmd(["pactl", "list", "short", "sinks"], timeout=3)
        for line in res.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and parts[1] != "effect_input.bt_eq" and not parts[1].startswith("bluez_output."):
                return parts[1]
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return ""


def get_sink_volume(sink_name: str = "effect_input.bt_eq") -> int:
    """Return current volume percentage (0..150) of a PipeWire/Pulse sink, or -1."""
    if not sink_name or not _SINK_NAME_RE.fullmatch(sink_name):
        return -1
    try:
        res = run_c_cmd(["pactl", "get-sink-volume", "--", sink_name], timeout=2)
        if res.returncode == 0:
            m = re.search(r"(\d+)%", res.stdout)
            if m:
                return max(0, min(150, int(m.group(1))))
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return -1


def set_sink_volume(pct: int, sink_name: str = "effect_input.bt_eq") -> None:
    """Set PipeWire/Pulse sink volume percentage (clamped 0..150)."""
    if not sink_name or not _SINK_NAME_RE.fullmatch(sink_name):
        return
    clamped = max(0, min(150, int(pct)))
    try:
        run_c_cmd(["pactl", "set-sink-volume", "--", sink_name, f"{clamped}%"], timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass


def activate_eq_sink() -> None:
    """Set effect_input.bt_eq as default sink, unmute it, and keep its gain transparent at 100%."""
    for cmd in (
        ["pactl", "set-default-sink", "effect_input.bt_eq"],
        ["pactl", "set-sink-mute", "effect_input.bt_eq", "0"],
        ["pactl", "set-sink-volume", "effect_input.bt_eq", "100%"],
    ):
        try:
            run_c_cmd(cmd, timeout=3)
        except (OSError, subprocess.SubprocessError):
            pass


def write_pipewire_eq_conf(aeq_filters: list[dict]) -> bytes:
    padded = _sanitize_autoeq_filters(aeq_filters)
    while len(padded) < 12:
        padded.append({"type": "PK", "freq": 1000.0, "q": 1.0, "gain": 0.0})
    nodes_lines = [
        '                    { type = builtin name = eq_preamp label = linear control = { "Mult" = 1.0 "Add" = 0.0 } }'
    ]
    node_names = ["eq_preamp"]
    for idx, f in enumerate(padded, start=1):
        name = f"aeq_{idx}"
        node_names.append(name)
        label = FILTER_TYPE_MAP.get(f.get("type", "PK"), "bq_peaking")
        freq = float(f.get("freq", 1000.0))
        q_val = float(f.get("q", 1.0))
        gain = float(f.get("gain", 0.0))
        nodes_lines.append(
            f'                    {{ type = builtin name = {name} label = {label} control = {{ "Freq" = {freq} "Q" = {q_val} "Gain" = {gain} }} }}'
        )

    iso_defs = [
        (1, "bq_lowshelf", 31.0, 0.707),
        (2, "bq_peaking", 62.0, 1.4),
        (3, "bq_peaking", 125.0, 1.4),
        (4, "bq_peaking", 250.0, 1.4),
        (5, "bq_peaking", 500.0, 1.4),
        (6, "bq_peaking", 1000.0, 1.4),
        (7, "bq_peaking", 2000.0, 1.4),
        (8, "bq_peaking", 4000.0, 1.4),
        (9, "bq_peaking", 8000.0, 1.4),
        (10, "bq_highshelf", 16000.0, 0.707),
    ]
    for idx, label, freq, q_val in iso_defs:
        name = f"eq_band_{idx}"
        node_names.append(name)
        nodes_lines.append(
            f'                    {{ type = builtin name = {name} label = {label} control = {{ "Freq" = {freq} "Q" = {q_val} "Gain" = 0.0 }} }}'
        )

    links_lines = [
        f'                    {{ output = "{node_names[i]}:Out" input = "{node_names[i + 1]}:In" }}'
        for i in range(len(node_names) - 1)
    ]

    conf_text = (
        "context.modules = [\n"
        "    { name = libpipewire-module-filter-chain\n"
        "        args = {\n"
        '            node.description = "Equalizer"\n'
        '            media.name       = "Equalizer"\n'
        "            filter.graph = {\n"
        "                nodes = [\n"
        + "\n".join(nodes_lines) + "\n"
        "                ]\n"
        "                links = [\n"
        + "\n".join(links_lines) + "\n"
        "                ]\n"
        "            }\n"
        "            audio.channels = 2\n"
        f"            audio.position = {chr(91)} FL FR {chr(93)}\n"
        "            capture.props = {\n"
        '                node.name   = "effect_input.bt_eq"\n'
        '                media.class = Audio/Sink\n'
        "            }\n"
        "            playback.props = {\n"
        '                node.name    = "effect_output.bt_eq"\n'
        "                node.passive = true\n"
        "            }\n"
        "        }\n"
        "    }\n"
        "]\n"
    )
    conf_bytes = conf_text.encode("utf-8")
    atomic_write_bytes(PIPEWIRE_EQ_CONF, conf_bytes, mode=0o600)
    return conf_bytes


def _rollback_pipewire_eq_conf(
    had_prev: bool, prev_conf: bytes | None, expected_written: bytes
) -> tuple[bool, str]:
    """Restore previous PipeWire EQ config if unchanged and restart PipeWire."""
    try:
        current = read_bounded_bytes(PIPEWIRE_EQ_CONF, max_bytes=262144)
    except OSError as exc:
        return False, f"rollback aborted: cannot verify current config ({exc})"
    if current != expected_written:
        return False, "rollback aborted: config was modified externally during restart"

    try:
        if had_prev:
            if prev_conf is None:
                return False, "rollback aborted: missing backup bytes"
            atomic_write_bytes(PIPEWIRE_EQ_CONF, prev_conf, mode=0o600)
        else:
            unlink_non_symlink(PIPEWIRE_EQ_CONF)
    except OSError as exc:
        return False, f"rollback failed while restoring config: {exc}"

    try:
        res = run_c_cmd(["systemctl", "--user", "restart", "pipewire"], timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"config restored, but PipeWire recovery restart failed: {exc}"

    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip() or f"exit {res.returncode}"
        return False, f"config restored, but PipeWire recovery restart failed: {detail}"
    if had_prev:
        for _ in range(16):
            if find_eq_node_id():
                return True, ""
            time.sleep(0.5)
        return False, "config restored and PipeWire restarted, but BT EQ node did not recover"
    return True, ""


def _format_failure_with_rollback(base_err: str, rb_ok: bool, rb_err: str) -> str:
    if rb_ok:
        return f"{base_err}; rolled back config"
    return f"{base_err}; {rb_err}"


def _apply_pipewire_eq_conf_and_restart_tx(
    aeq_filters: list[dict], wait_for_bt: bool = False
) -> tuple[bool, str, tuple[bool, bytes | None, bytes] | None]:
    """Write 60-bt-eq.conf under an exclusive file lock, restart PipeWire, and return rollback metadata."""
    lock_cm = pipewire_eq_lock()
    try:
        lock_cm.__enter__()
    except OSError as exc:
        return False, f"Cannot acquire PipeWire EQ lock: {exc}", None

    try:
        try:
            prev_conf = read_bounded_bytes(PIPEWIRE_EQ_CONF, max_bytes=262144)
        except OSError as exc:
            return False, f"Cannot read existing PipeWire EQ config for backup: {exc}", None
        had_prev = prev_conf is not None

        try:
            written_bytes = write_pipewire_eq_conf(aeq_filters)
        except OSError as exc:
            return False, f"Failed to write PipeWire EQ config: {exc}", None

        tx_info = (had_prev, prev_conf, written_bytes)
        try:
            res = run_c_cmd(["systemctl", "--user", "restart", "pipewire"], timeout=10)
        except (OSError, subprocess.SubprocessError) as exc:
            rb_ok, rb_err = _rollback_pipewire_eq_conf(*tx_info)
            return False, _format_failure_with_rollback(f"PipeWire restart failed: {exc}", rb_ok, rb_err), None

        if res.returncode != 0:
            rb_ok, rb_err = _rollback_pipewire_eq_conf(*tx_info)
            detail = (res.stderr or res.stdout or "").strip() or f"exit {res.returncode}"
            return False, _format_failure_with_rollback(f"PipeWire restart failed: {detail}", rb_ok, rb_err), None

        for _ in range(16):
            time.sleep(0.5)
            eq_ready = bool(find_eq_node_id())
            bt_ready = True if not wait_for_bt else bool(find_bt_sink_name())
            if eq_ready and bt_ready:
                return True, "", tx_info

        if not find_eq_node_id():
            rb_ok, rb_err = _rollback_pipewire_eq_conf(*tx_info)
            return False, _format_failure_with_rollback("PipeWire EQ sink failed to start after restart", rb_ok, rb_err), None
        return True, "", tx_info
    finally:
        lock_cm.__exit__(None, None, None)
