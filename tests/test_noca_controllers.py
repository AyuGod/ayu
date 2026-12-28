"""Unit and integration checks for A.Y.U.'s NOCA-adapted computer, UIA & browser controllers."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from actions.system.computer_controller import (
    PhysicalInputGuard,
    capture_screen,
    check_state_freshness,
    computer_control_structured,
    grid_point,
    grid_region,
    list_windows,
    zoom_screenshot,
)
from actions.system.computer_uia import uia_snapshot
from actions.system.browser_controller import browser_control_structured


def test_grid_point_and_region_bounds():
    assert grid_point((1920, 1080), 1000, 0, 0) == (0, 0)
    assert grid_point((1920, 1080), 1000, 1000, 1000) == (1919, 1079)
    assert grid_point((1920, 1080), 1000, 500, 500) == (960, 540)

    left, top, w, h = grid_region((1920, 1080), 1000, 100, 200, 300, 400)
    assert (left, top) == (192, 216)
    assert w == 576 and h == 432

    with pytest.raises(ValueError):
        grid_point((1920, 1080), 1000, 1001, 0)
    with pytest.raises(ValueError):
        grid_region((1920, 1080), 1000, 800, 0, 300, 100)


def test_physical_input_guard_releases_in_lifo_order():
    events: list[tuple] = []
    guard = PhysicalInputGuard(
        key_sender=lambda vk, up: events.append(("key", vk, up)),
        mouse_sender=lambda flag, *a, **kw: events.append(("mouse", flag)),
    )
    guard.key_down(0x11)  # Ctrl
    guard.key_down(0x10)  # Shift
    guard.mouse_down("left")
    assert guard.held_keys == [0x11, 0x10]
    assert guard.held_buttons == ["left"]

    res = guard.release_all()
    assert res == {"released_keys": 2, "released_buttons": 1}
    assert guard.held_keys == []
    assert guard.held_buttons == []
    released_keys = [e[1] for e in events if e[0] == "key" and e[2] is True]
    assert released_keys == [0x10, 0x11]


def test_list_windows_capture_zoom_and_freshness(tmp_path: Path):
    wins = list_windows(limit=10)
    assert isinstance(wins, list)

    out = tmp_path / "shot.png"
    res = capture_screen(save_path=out, draw_cursor=True)
    assert res["success"] is True
    assert res["state_id"].startswith("scr_")
    assert res["geometry"]["width"] > 0 and res["geometry"]["height"] > 0
    assert out.is_file() and out.stat().st_size > 100

    # Local zoom_screenshot with exact coordinate back-mapping
    zoom_out = tmp_path / "zoom.png"
    z = zoom_screenshot(res["state_id"], 100, 100, 300, 200, output_width=600, save_path=zoom_out)
    assert z["success"] is True, z
    assert z["crop_size"] == {"width": 600, "height": 400}
    assert z["coordinate_mapping"]["original_pixels_per_crop_pixel_x"] == pytest.approx(0.5)
    assert zoom_out.is_file()

    # Freshness guard rejects unknown state_id
    ok, reason = check_state_freshness(expected_state_id="scr_does_not_exist")
    assert ok is False and reason

    blocked = computer_control_structured({"action": "click", "expected_state_id": "scr_does_not_exist"})
    assert blocked["success"] is False and blocked.get("stale_state") is True

    unknown = computer_control_structured({"action": "does_not_exist"})
    assert unknown["success"] is False


def test_uia_snapshot_runs_on_windows():
    wins = list_windows(limit=5)
    target_hwnd = wins[0]["hwnd"] if wins else None
    res = uia_snapshot(hwnd=target_hwnd, max_elements=15)
    assert "success" in res and "elements" in res


def test_voice_tool_registry_exposes_both_controllers():
    from tools.registry.tool import fetch_active_tool_declarations

    names = {t.get("name") for t in fetch_active_tool_declarations() if isinstance(t, dict)}
    assert "computer_control" in names
    assert "browser_control" in names


@pytest.mark.asyncio
async def test_browser_controller_full_feature_roundtrip():
    html_url = (
        "data:text/html,"
        "<html><title>AYU Test</title><head><style>body{font-family:sans-serif;}</style></head><body>"
        "<h1>Welcome to AYU Browser Test</h1>"
        "<input id='q' placeholder='Search'/>"
        "<input id='chk' type='checkbox' checked/>"
        "<a href='https://example.com'>Example Link</a>"
        "<select id='sel'><option value='a'>Alpha</option><option value='b'>Beta</option></select>"
        "<button onclick=\"document.getElementById('out').innerText='OK:'+document.getElementById('q').value\">Go</button>"
        "<button disabled>Locked</button>"
        "<div id='out'>WAIT</div>"
        "</body></html>"
    )
    try:
        nav = await browser_control_structured(
            {"action": "navigate", "url": html_url, "headless": True, "persistent": False}
        )
        assert nav["success"] is True, nav
        assert nav["title"] == "AYU Test"
        els = nav["elements"]
        assert len(els) >= 5

        # Rich metadata check
        link_el = next(e for e in els if e["tag"] == "a")
        assert link_el.get("href") == "https://example.com"
        chk_el = next(e for e in els if e.get("type") == "checkbox")
        assert chk_el.get("checked") is True
        locked_el = next(e for e in els if e.get("label") == "Locked")
        assert locked_el.get("disabled") is True

        # Clean readable text extraction
        txt = await browser_control_structured({"action": "extract_text"})
        assert txt["success"] is True and "Welcome to AYU Browser Test" in txt["text"]

        # Dropdown options & selection
        sel_idx = next(e["index"] for e in els if e["tag"] == "select")
        opts = await browser_control_structured({"action": "get_dropdown_options", "index": sel_idx})
        assert opts["success"] is True and len(opts["options"]) == 2
        picked = await browser_control_structured({"action": "select_dropdown_option", "index": sel_idx, "label": "Beta"})
        assert picked["success"] is True and picked["selected"] == ["b"]

        # scroll_to_text
        sc = await browser_control_structured({"action": "scroll_to_text", "text": "Welcome to AYU"})
        assert sc["success"] is True

        # type + click + tabs
        inp_idx = next(e["index"] for e in els if e["tag"] == "input" and e.get("type") != "checkbox")
        btn_idx = next(e["index"] for e in els if e["tag"] == "button" and not e.get("disabled"))
        assert (await browser_control_structured({"action": "type", "index": inp_idx, "text": "hello"}))["success"] is True
        assert (await browser_control_structured({"action": "click", "index": btn_idx}))["success"] is True
        tabs = await browser_control_structured({"action": "tabs"})
        assert tabs["success"] is True and len(tabs["tabs"]) >= 1
    finally:
        closed = await browser_control_structured({"action": "close"})
        assert closed["success"] is True
