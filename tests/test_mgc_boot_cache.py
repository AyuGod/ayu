"""Unit tests for MgcAdapter boot discovery cache and background scan."""

from __future__ import annotations

import pathlib
import sys
import threading
import time
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for p in (str(ROOT), str(SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from mgc import adapter as mgc_adapter
from mgc.core import Gateway, Registry
from mgc.scan.detectors import DiscoveryItem


def _make_adapter(tmp_path: pathlib.Path) -> mgc_adapter.MgcAdapter:
    reg = Registry()
    gw = Gateway(reg)
    return mgc_adapter.MgcAdapter(gw, project_root=tmp_path)


def test_discovery_cache_hit_skips_repo_scans(tmp_path: pathlib.Path):
    fake_bridge = DiscoveryItem(
        kind="sqlite_bridge",
        name="whatsapp_test",
        platform="whatsapp",
        file_path=tmp_path / "messages.db",
        hints={
            "db_path": "messages.db",
            "table": "messages",
            "id_col": "id",
            "chat_col": "chat_jid",
            "sender_col": "sender",
            "text_col": "content",
            "ts_col": "timestamp",
        },
    )
    fake_dir = tmp_path / ".config" / "mgc"
    fake_dir.mkdir(parents=True, exist_ok=True)
    with (
        patch.object(mgc_adapter.mgcfile, "MGC_DIR", fake_dir),
        patch.object(mgc_adapter, "load_detector_rules", return_value={}),
        patch.object(mgc_adapter, "discover_sqlite_chat_stores", return_value=[fake_bridge]) as m_bridges,
        patch.object(mgc_adapter, "discover_routes_and_outbound", return_value=([], [])) as m_routes,
    ):
        a1 = _make_adapter(tmp_path)
        s1 = a1.discover(write_stubs=False, use_cache=True)
        assert s1.cache_hit is False
        assert m_bridges.call_count == 1
        assert m_routes.call_count == 1

        # Second call hits cache — zero repo scans
        a2 = _make_adapter(tmp_path)
        s2 = a2.discover(write_stubs=False, use_cache=True)
        assert s2.cache_hit is True
        assert len(s2.sqlite_bridges) == 1
        assert m_bridges.call_count == 1
        assert m_routes.call_count == 1

        # force_rescan bypasses cache
        s3 = a2.discover(write_stubs=False, use_cache=True, force_rescan=True)
        assert s3.cache_hit is False
        assert m_bridges.call_count == 2


def test_background_scan_does_not_block_discover(tmp_path: pathlib.Path):
    fake_dir = tmp_path / ".config" / "mgc"
    fake_dir.mkdir(parents=True, exist_ok=True)
    started = threading.Event()
    release = threading.Event()

    def _slow_scan(*args, **kwargs):
        started.set()
        release.wait(timeout=2.0)
        return {"config_scan": {"mcp_servers_detected": [{"name": "demo"}]}}

    with (
        patch.object(mgc_adapter.mgcfile, "MGC_DIR", fake_dir),
        patch.object(mgc_adapter, "load_detector_rules", return_value={}),
        patch.object(mgc_adapter, "discover_sqlite_chat_stores", return_value=[]),
        patch.object(mgc_adapter, "discover_routes_and_outbound", return_value=([], [])),
        patch("mgc.scan.mgc_scanner.run_full_scan", side_effect=_slow_scan),
    ):
        a = _make_adapter(tmp_path)
        t0 = time.monotonic()
        a.discover(write_stubs=True, use_cache=True, background_scan=True)
        elapsed = time.monotonic() - t0
        assert elapsed < 0.5
        assert started.wait(timeout=1.0)
        release.set()

