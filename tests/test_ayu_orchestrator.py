"""
tests/test_ayu_orchestrator.py
═══════════════════════════════════════════════════════════════════════════════
Unit and integration tests for AYU Central Process Manager, Launcher, & Doctor.
"""

import importlib.util
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.core.daemon_manager import DaemonSpec, DaemonStatus, ProcessManager, get_daemon_specs

_LAUNCHER_INIT = Path(__file__).resolve().parent.parent / "src" / "dashboard.ts" / ".launcher" / "__init__.py"
_SPEC = importlib.util.spec_from_file_location(
    "dts_launcher",
    str(_LAUNCHER_INIT),
    submodule_search_locations=[str(_LAUNCHER_INIT.parent)],
)
assert _SPEC is not None and _SPEC.loader is not None
_DTS_LAUNCHER = importlib.util.module_from_spec(_SPEC)
sys.modules["dts_launcher"] = _DTS_LAUNCHER
_SPEC.loader.exec_module(_DTS_LAUNCHER)
AyuDoctor = _DTS_LAUNCHER.AyuDoctor
WindowLauncher = _DTS_LAUNCHER.WindowLauncher


def test_daemon_specs_window_modes():
    """Verify daemon specs configure expected window routing according to requirements."""
    specs = get_daemon_specs()
    assert "whatsapp-mcp" in specs
    assert "run_mgc" in specs
    assert "instagram-mcp" in specs

    # Requirement: whatsapp-mcp in separate WT window
    assert specs["whatsapp-mcp"].window_mode == "separate"
    assert specs["whatsapp-mcp"].port == 8080

    # Requirement: run_mgc in separate WT window
    assert specs["run_mgc"].window_mode == "separate"
    assert specs["run_mgc"].port == 7070

    # Requirement: instagram-mcp in same terminal window
    assert specs["instagram-mcp"].window_mode == "in_process"
    assert specs["instagram-mcp"].port is None

    # Requirement: ayu-boot system daemon
    assert "ayu-boot" in specs
    assert specs["ayu-boot"].window_mode == "system"


def test_process_manager_status_and_idempotency(tmp_path, monkeypatch):
    """Test idempotency: running daemons are not re-launched."""
    monkeypatch.setattr("src.core.daemon_manager.PIDS_FILE", tmp_path / "pids.json")
    monkeypatch.setattr("src.core.daemon_manager.STATE_FILE", tmp_path / "state.json")

    mgr = ProcessManager()

    # Mock finding running process
    mock_proc = MagicMock()
    mock_proc.pid = 9999
    mock_proc.create_time.return_value = 1000.0
    mock_proc.cpu_percent.return_value = 1.5
    mock_proc.memory_info.return_value.rss = 32 * 1024 * 1024

    with patch.object(mgr, "find_running_process", return_value=mock_proc):
        with patch.object(mgr, "is_port_open", return_value=True):
            status = mgr.get_status("whatsapp-mcp")
            assert status.state == "HEALTHY"
            assert status.pid == 9999
            assert status.port_open is True

            # Test launcher idempotency
            launcher = WindowLauncher(mgr)
            success, msg = launcher.launch_daemon("whatsapp-mcp", force=False)
            assert success is True
            assert "[IDEMPOTENT]" in msg


def test_doctor_detects_crashed_daemon(tmp_path, monkeypatch):
    """Test Doctor flags crashed state when daemon abruptly terminates."""
    monkeypatch.setattr("src.core.daemon_manager.PIDS_FILE", tmp_path / "pids.json")
    monkeypatch.setattr("src.core.daemon_manager.STATE_FILE", tmp_path / "state.json")

    mgr = ProcessManager()
    mgr.record_crash("run_mgc", exit_code=1, reason="Simulated exception")

    with patch.object(mgr, "find_running_process", return_value=None):
        doc = AyuDoctor(mgr)
        diagnostics = doc.run_diagnostics()

        mgc_diag = next((d for d in diagnostics if d.target == "run_mgc"), None)
        assert mgc_diag is not None
        assert mgc_diag.status == "CRASHED"
        assert "terminated unexpectedly" in mgc_diag.details


def test_window_launcher_routing():
    """Verify launcher directs tab vs separate-window vs in-process daemons properly."""
    mgr = MagicMock()
    mock_status = DaemonStatus(
        name="test",
        display_name="Test",
        state="STOPPED",
        pid=None,
        port=None,
        port_open=False,
        uptime_seconds=0.0,
        cpu_percent=0.0,
        memory_mb=0.0,
        restarts=0,
        window_mode="separate",
        message="",
    )
    mgr.get_status.return_value = mock_status
    launcher = WindowLauncher(mgr)
    launcher.wt_path = "C:\\Windows\\System32\\wt.exe"

    with patch.object(launcher, "_launch_tab", return_value=(True, "tab ok")) as mock_tab:
        with patch.object(launcher, "_launch_separate_window", return_value=(True, "separate ok")) as mock_sep:
            with patch.object(launcher, "_launch_in_process", return_value=(True, "in_process ok")) as mock_in:
                # Default: use_tabs=True -> calls _launch_tab
                launcher.launch_daemon("whatsapp-mcp", use_tabs=True)
                assert mock_tab.called

                # Opt-out: use_tabs=False -> calls _launch_separate_window
                launcher.launch_daemon("whatsapp-mcp", use_tabs=False)
                assert mock_sep.called

                # In-process daemon
                launcher.launch_daemon("instagram-mcp")
                assert mock_in.called


def test_state_json_structure_and_health_fields(tmp_path, monkeypatch):
    """Verify state.json writes status (HEALTHY/UNHEALTHY), state (starting/running/crash/stopped), and working_condition."""
    import json
    from src.core.daemon_manager import STATE_FILE, PIDS_FILE

    monkeypatch.setattr("src.core.daemon_manager.PIDS_FILE", tmp_path / "pids.json")
    monkeypatch.setattr("src.core.daemon_manager.STATE_FILE", tmp_path / "state.json")

    mgr = ProcessManager()

    # 1. Stopped daemon
    with patch.object(mgr, "find_running_process", return_value=None):
        st = mgr.get_status("whatsapp-mcp")
        assert st.state == "STOPPED"
        assert st.status == "UNHEALTHY"
        assert "Offline" in st.working_condition

    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert state["whatsapp-mcp"]["status"] == "UNHEALTHY"
    assert state["whatsapp-mcp"]["state"] == "stopped"
    assert "working_condition" in state["whatsapp-mcp"]
    assert "latest_logs" in state["whatsapp-mcp"]

    # 2. Running daemon
    mock_proc = MagicMock()
    mock_proc.pid = 4321
    mock_proc.create_time.return_value = 1000.0
    mock_proc.cpu_percent.return_value = 2.0
    mock_proc.memory_info.return_value.rss = 64 * 1024 * 1024

    with patch.object(mgr, "find_running_process", return_value=mock_proc):
        with patch.object(mgr, "is_port_open", return_value=True):
            st = mgr.get_status("whatsapp-mcp")
            assert st.state == "HEALTHY"
            assert st.status == "HEALTHY"
            assert "Operational" in st.working_condition

    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert state["whatsapp-mcp"]["status"] == "HEALTHY"
    assert state["whatsapp-mcp"]["state"] == "running"
    assert state["whatsapp-mcp"]["working_condition"].startswith("Operational")
    assert state["whatsapp-mcp"]["pid"] == 4321

