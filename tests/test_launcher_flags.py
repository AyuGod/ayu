"""
Tests for all 10 AYU launcher flags across cli/main.py, bootstrap.py, and ayu.ps1.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
LAUNCHER_DIR = SRC / "dashboard.ts" / ".launcher"
for p in (str(ROOT), str(SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)


def _load_launcher_pkg():
    if "dts_launcher" in sys.modules:
        return sys.modules["dts_launcher"]
    spec = importlib.util.spec_from_file_location(
        "dts_launcher",
        str(LAUNCHER_DIR / "__init__.py"),
        submodule_search_locations=[str(LAUNCHER_DIR)],
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["dts_launcher"] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_cli():
    _load_launcher_pkg()
    spec = importlib.util.spec_from_file_location(
        "dts_launcher_cli_main",
        str(LAUNCHER_DIR / "cli" / "main.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cli_launch_flag_translation_and_validation():
    cli = _load_cli()
    captured = []

    def _fake_call(cmd, cwd=None):
        captured.append(cmd)
        return 0

    with patch.object(cli.subprocess, "call", side_effect=_fake_call):
        for flag, expected_ps in (
            ("--tabs", "-Tabs"),
            ("--no-wt", "-NoWt"),
            ("--in-wt", "-InWt"),
            ("--separate-windows", "-SeparateWindows"),
            ("--no-clean", "-NoClean"),
            ("--keep-zombies", "-KeepZombies"),
            ("--clean", "-CleanZombies"),
            ("--clean-zombies", "-CleanZombies"),
            ("--setup-only", "-SetupOnly"),
            ("--skip-dependencies", "-SkipDependencies"),
        ):
            rc = cli.main([flag])
            assert rc == 0
            assert expected_ps in captured[-1], f"{flag} did not map to {expected_ps}"

        # --no-tabs & --no-services pass through to run_dts.py
        assert cli.main(["--no-tabs"]) == 0
        assert "--no-tabs" in captured[-1]
        assert cli.main(["--no-services"]) == 0
        assert "--no-services" in captured[-1]

        # Unknown flag fails cleanly without launching ayu.ps1
        before = len(captured)
        assert cli.main(["--tabs", "--unknown-flag"]) == 2
        assert len(captured) == before


def test_bootstrap_all_modes_and_flags(monkeypatch):
    _load_launcher_pkg()
    import dts_launcher.bootstrap as bs

    monkeypatch.delenv("_DTS_TABS_SPAWNED", raising=False)
    monkeypatch.delenv("_DTS_CLEANED", raising=False)
    main_script = ROOT / "run_dts.py"

    # 1. --no-services -> skips all daemons
    with patch.object(bs, "ProcessManager") as pm_cls, patch.object(bs, "WindowLauncher") as wl_cls:
        assert bs.bootstrap_dts_services(main_script, ["run_dts.py", "--no-services"]) is False
        pm_cls.assert_not_called()
        wl_cls.assert_not_called()

    # 2. --no-tabs -> headless services (NOT no_services!), clean_zombies=True
    with patch.object(bs, "ProcessManager") as pm_cls:
        pm_cls.return_value.launch_headless_services.return_value = {"pc-monitor": "ok"}
        assert bs.bootstrap_dts_services(main_script, ["run_dts.py", "--no-tabs"]) is False
        pm_cls.return_value.launch_headless_services.assert_called_once_with(bs.DEFAULT_SERVICES, clean_zombies=True)

    # 3. --tabs (outside WT) -> launch_dts_stack returns True to exit outer stub
    with patch.object(bs, "WindowLauncher") as wl_cls:
        wl_cls.return_value.launch_dts_stack.return_value = (True, {"run_mgc": "queued"})
        assert bs.bootstrap_dts_services(main_script, ["run_dts.py", "--tabs"]) is True
        _, kwargs = wl_cls.return_value.launch_dts_stack.call_args
        assert kwargs["clean_zombies"] is True

    # 4. --tabs + --in-wt -> does NOT respawn WT window, runs headless in child
    with patch.object(bs, "WindowLauncher") as wl_cls, patch.object(bs, "ProcessManager") as pm_cls:
        pm_cls.return_value.launch_headless_services.return_value = {}
        assert bs.bootstrap_dts_services(main_script, ["run_dts.py", "--tabs", "--in-wt"]) is False
        wl_cls.return_value.launch_dts_stack.assert_not_called()

    # 5. --separate-windows + --no-wt + --no-clean -> launch_all(use_wt=False, use_tabs=False, clean_zombies=False)
    with patch.object(bs, "ProcessManager") as pm_cls, patch.object(bs, "WindowLauncher") as wl_cls:
        wl_cls.return_value.launch_all.return_value = {"whatsapp-mcp": (True, "ok")}
        assert bs.bootstrap_dts_services(
            main_script, ["run_dts.py", "--separate-windows", "--no-wt", "--no-clean"]
        ) is False
        wl_cls.return_value.launch_all.assert_called_once_with(
            force=True, use_wt=False, use_tabs=False, clean_zombies=False
        )

    # 6. --keep-zombies -> clean_zombies=False on headless
    with patch.object(bs, "ProcessManager") as pm_cls:
        pm_cls.return_value.launch_headless_services.return_value = {}
        assert bs.bootstrap_dts_services(main_script, ["run_dts.py", "--keep-zombies"]) is False
        pm_cls.return_value.launch_headless_services.assert_called_once_with(bs.DEFAULT_SERVICES, clean_zombies=False)

    # 7. --clean / --clean-zombies -> clean_zombies=True
    with patch.object(bs, "ProcessManager") as pm_cls:
        pm_cls.return_value.launch_headless_services.return_value = {}
        assert bs.bootstrap_dts_services(main_script, ["run_dts.py", "--clean"]) is False
        pm_cls.return_value.launch_headless_services.assert_called_once_with(bs.DEFAULT_SERVICES, clean_zombies=True)

