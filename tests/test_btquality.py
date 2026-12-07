"""Offline deterministic unit tests for simonez.btquality scripts."""

import io
import json
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bt_ldac_quality
import eq_manager
import fs_safety
import pw_eq_config


class BtQualityTests(unittest.TestCase):
    def test_fs_safety_rejects_symlink_and_oversized_and_atomic_0600(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "state.json"
            fs_safety.atomic_write_bytes(target, b'{"ok":true}', mode=0o600)
            self.assertEqual(fs_safety.read_bounded_bytes(target, max_bytes=64), b'{"ok":true}')
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

            big = root / "big.txt"
            fs_safety.atomic_write_bytes(big, b"x" * 128, mode=0o600)
            with self.assertRaises(PermissionError):
                fs_safety.read_bounded_bytes(big, max_bytes=64)

            sym = root / "sym.json"
            sym.symlink_to(target)
            with self.assertRaises(OSError):
                fs_safety.read_bounded_bytes(sym, max_bytes=64)
            with self.assertRaises(OSError):
                fs_safety.atomic_write_bytes(sym, b"{}", mode=0o600)

    def test_load_eq_state_sanitizes_corrupt_types_and_nan_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "eq_state.json"
            with mock.patch.object(eq_manager, "EQ_STATE_PATH", state_path):
                state_path.write_text("[1, 2, 3]", encoding="utf-8")
                loaded = eq_manager.load_eq_state()
                self.assertIsInstance(loaded, dict)
                self.assertFalse(loaded["enabled"])
                self.assertEqual(loaded["bands"], [0.0] * 10)

                corrupt = {
                    "enabled": True,
                    "preset": "Custom",
                    "autoeqActive": True,
                    "autoeqFilters": [
                        {"type": "PK", "freq": float("nan"), "q": 1.0, "gain": 2.0},
                        {"type": "BAD", "freq": 1000.0, "q": 1.0, "gain": 2.0},
                        {"type": "PK", "freq": 1000.0, "q": 1.4, "gain": 3.5},
                    ],
                }
                state_path.write_text(json.dumps(corrupt, allow_nan=True), encoding="utf-8")
                loaded2 = eq_manager.load_eq_state()
                self.assertEqual(len(loaded2["autoeqFilters"]), 1)
                self.assertEqual(loaded2["autoeqFilters"][0]["freq"], 1000.0)

    def test_fresh_install_eq_bootstrap_creates_conf_and_rolls_back_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            conf_path = root / "60-bt-eq.conf"
            state_path = root / "eq_state.json"
            lock_path = root / "pipewire-eq.lock"

            @contextmanager
            def _fake_lock():
                yield

            node_calls = {"n": 0}

            def _fake_find_node(pw_nodes=None):
                node_calls["n"] += 1
                return "" if node_calls["n"] == 1 else "42"

            def _fake_run_cmd(cmd, timeout=3.0, input_text=None):
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with (
                mock.patch.object(pw_eq_config, "PIPEWIRE_EQ_CONF", conf_path),
                mock.patch.object(eq_manager, "PIPEWIRE_EQ_CONF", conf_path),
                mock.patch.object(eq_manager, "EQ_STATE_PATH", state_path),
                mock.patch.object(pw_eq_config, "PIPEWIRE_EQ_LOCK", lock_path),
                mock.patch.object(pw_eq_config, "pipewire_eq_lock", _fake_lock),
                mock.patch.object(eq_manager, "pipewire_eq_lock", _fake_lock),
                mock.patch.object(pw_eq_config, "find_eq_node_id", side_effect=_fake_find_node),
                mock.patch.object(eq_manager, "find_eq_node_id", side_effect=_fake_find_node),
                mock.patch.object(pw_eq_config, "run_c_cmd", side_effect=_fake_run_cmd),
                mock.patch.object(eq_manager, "run_c_cmd", side_effect=_fake_run_cmd),
                mock.patch.object(pw_eq_config.time, "sleep", return_value=None),
            ):
                prev = eq_manager._default_eq_state()
                nxt = eq_manager._default_eq_state()
                nxt["enabled"] = True
                nxt["preset"] = "Bass"
                nxt["bands"] = list(eq_manager.EQ_PRESETS["Bass"])
                ok, err = eq_manager.commit_eq_update(prev, nxt, pw_nodes=[])
                self.assertTrue(ok, err)
                self.assertTrue(conf_path.exists())
                self.assertTrue(state_path.exists())

                # Verify rollback deletes newly created conf when pw-cli fails
                conf_path.unlink()
                state_path.unlink()
                node_calls["n"] = 0

                def _fail_pw_cli(cmd, timeout=3.0, input_text=None):
                    if cmd[:2] == ["pw-cli", "set-param"]:
                        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="pw-cli error")
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

                with mock.patch.object(eq_manager, "run_c_cmd", side_effect=_fail_pw_cli):
                    ok2, err2 = eq_manager.commit_eq_update(prev, nxt, pw_nodes=[])
                    self.assertFalse(ok2)
                    self.assertIn("rolled back config", err2)
                    self.assertFalse(conf_path.exists())

    def test_get_status_is_strictly_read_only(self) -> None:
        fake_state = eq_manager._default_eq_state()
        fake_state["enabled"] = True
        fake_state["autoeqActive"] = True
        fake_state["autoeqFilters"] = [{"type": "PK", "freq": 1000.0, "q": 1.0, "gain": 2.0}]

        with (
            mock.patch.object(bt_ldac_quality, "read_quality", return_value="mq"),
            mock.patch.object(bt_ldac_quality, "read_aac_mode", return_value="5"),
            mock.patch.object(bt_ldac_quality, "get_bt_device_info", return_value=("", "", "", "", [])),
            mock.patch.object(bt_ldac_quality, "get_sink_telemetry", return_value={"codec": "PCM 48k", "sample": "48000Hz"}),
            mock.patch.object(bt_ldac_quality, "get_pw_top_telemetry", return_value={}),
            mock.patch.object(bt_ldac_quality, "get_usb_power_telemetry", return_value={}),
            mock.patch.object(bt_ldac_quality, "get_bt_battery_telemetry", return_value={}),
            mock.patch.object(bt_ldac_quality, "get_system_rate_info", return_value=(0, 48000)),
            mock.patch.object(bt_ldac_quality, "get_sink_supported_rates", return_value=[48000]),
            mock.patch.object(bt_ldac_quality, "get_bt_adapters", return_value=[]),
            mock.patch.object(bt_ldac_quality, "_load_pw_dump", return_value=[]),
            mock.patch.object(bt_ldac_quality, "load_eq_state", return_value=fake_state),
            mock.patch.object(bt_ldac_quality, "save_last_bt_device") as m_save_dev,
            mock.patch.object(bt_ldac_quality, "commit_eq_update") as m_commit,
            mock.patch.object(bt_ldac_quality, "activate_eq_sink") as m_act,
            mock.patch.object(bt_ldac_quality, "set_sink_volume") as m_vol,
            mock.patch.object(bt_ldac_quality, "save_eq_state") as m_save_eq,
        ):
            res = bt_ldac_quality.build_status(allow_sync=False)
            self.assertTrue(res["ok"])
            m_save_dev.assert_not_called()
            m_commit.assert_not_called()
            m_act.assert_not_called()
            m_vol.assert_not_called()
            m_save_eq.assert_not_called()

    def test_cli_lock_oserror_returns_json_error_without_traceback(self) -> None:
        @contextmanager
        def _broken_lock():
            raise OSError("symlinked lock")
            yield

        buf = io.StringIO()
        with (
            mock.patch.object(bt_ldac_quality, "pipewire_eq_lock", _broken_lock),
            mock.patch.object(bt_ldac_quality, "build_status", return_value={"ok": False, "error": "Cannot acquire PipeWire EQ lock: symlinked lock"}),
            mock.patch.object(sys, "argv", ["bt_ldac_quality.py", "eq-toggle"]),
            redirect_stdout(buf),
        ):
            rc = bt_ldac_quality.main()
        self.assertEqual(rc, 1)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["ok"])
        self.assertIn("PipeWire EQ lock", payload["error"])

    def test_activate_eq_sink_and_apply_eq_live_preserve_sink_volume(self) -> None:
        recorded_cmds: list[list[str]] = []

        def _fake_run_cmd(cmd, timeout=3.0, input_text=None):
            recorded_cmds.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch.object(pw_eq_config, "run_c_cmd", side_effect=_fake_run_cmd):
            pw_eq_config.activate_eq_sink()

        self.assertEqual(
            recorded_cmds,
            [
                ["pactl", "set-default-sink", "effect_input.bt_eq"],
                ["pactl", "set-sink-mute", "effect_input.bt_eq", "0"],
            ],
        )

        with tempfile.TemporaryDirectory() as tmp:
            conf_path = Path(tmp) / "60-bt-eq.conf"
            conf_path.write_text("name = eq_preamp\n", encoding="utf-8")
            live_cmds: list[list[str]] = []

            def _fake_live_cmd(cmd, timeout=3.0, input_text=None):
                live_cmds.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            state = eq_manager._default_eq_state()
            state["enabled"] = True
            state["bands"] = [1.5] + [0.0] * 9

            @contextmanager
            def _fake_lock():
                yield

            with (
                mock.patch.object(eq_manager, "PIPEWIRE_EQ_CONF", conf_path),
                mock.patch.object(eq_manager, "pipewire_eq_lock", _fake_lock),
                mock.patch.object(eq_manager, "find_eq_node_id", return_value="42"),
                mock.patch.object(eq_manager, "run_c_cmd", side_effect=_fake_live_cmd),
                mock.patch.object(pw_eq_config, "run_c_cmd", side_effect=_fake_live_cmd),
            ):
                ok, err = eq_manager.apply_eq_live(state, pw_nodes=[])

            self.assertTrue(ok, err)
            self.assertIn(["pactl", "set-default-sink", "effect_input.bt_eq"], live_cmds)
            self.assertIn(["pactl", "set-sink-mute", "effect_input.bt_eq", "0"], live_cmds)
            self.assertFalse(any(cmd[:2] == ["pactl", "set-sink-volume"] for cmd in live_cmds))


if __name__ == "__main__":
    unittest.main()
