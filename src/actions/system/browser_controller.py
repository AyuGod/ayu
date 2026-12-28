"""
src/actions/system/browser_controller.py
═══════════════════════════════════════════════════════════════════════════════
Persistent Chromium Browser Controller for A.Y.U. (hands-free voice browsing).

Adapted from NOCA-0.0.2's `controllers/browser_controller/services/browser_controller.py`
using `playwright` + `bs4` (both already installed in `.venv` — zero new deps).

Defaults to a **headed** (visible) Chromium window with a **persistent user
profile** (saved logins/cookies) and optional `cdp_url` attach to an already
running Chrome/Edge instance.

Capabilities:
  - Persistent profile & CDP attach (`navigate`, `open`, `new_tab`,
    `switch_tab`, `close_tab`, `tabs`, `back`, `forward`, `reload`, `close`)
  - Rich element-indexed interactive DOM snapshot (`snapshot`): includes
    `href`, `checked`, `disabled`, `expanded`, `value`, `role`, `type`, `label`
  - Clean readable page text extraction (`extract_text`) via BeautifulSoup
  - Native `<select>` dropdowns (`get_dropdown_options`, `select_dropdown_option`)
  - Scroll & text targeting (`scroll`, `scroll_to_text`)
  - Actions by element index or CSS selector (`click`, `type`, `press`)
  - Download tracking (`downloads`) excluding partial `.crdownload`/`.part`/`.tmp`
  - Screenshot capture (`screenshot`)
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger("AYU.Actions.BrowserController")

_DEFAULT_DOWNLOADS = Path.home() / "Downloads"
_INDEX_ATTR = "data-ayu-idx"

_INDEX_ELEMENTS_JS = """
() => {
  const sel = 'a[href], button, input, textarea, select, [role="button"], [role="link"], [contenteditable="true"]';
  document.querySelectorAll('[data-ayu-idx]').forEach(el => el.removeAttribute('data-ayu-idx'));
  const els = Array.from(document.querySelectorAll(sel));
  const out = [];
  let idx = 0;
  for (const el of els) {
    const r = el.getBoundingClientRect();
    const st = window.getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden' || r.width < 2 || r.height < 2) continue;
    if (r.bottom < 0 || r.top > window.innerHeight + 80) continue;
    el.setAttribute('data-ayu-idx', String(idx));
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || '';
    const type = el.getAttribute('type') || '';
    const href = tag === 'a' ? (el.getAttribute('href') || '').slice(0, 120) : '';
    const val = (tag === 'input' || tag === 'textarea' || tag === 'select') ? String(el.value || '').slice(0, 80) : '';
    const checked = typeof el.checked === 'boolean' && (type === 'checkbox' || type === 'radio') ? el.checked : null;
    const disabled = Boolean(el.disabled || el.getAttribute('aria-disabled') === 'true');
    const expandedAttr = el.getAttribute('aria-expanded');
    const expanded = expandedAttr === 'true' ? true : (expandedAttr === 'false' ? false : null);
    const label = (
      el.innerText ||
      el.getAttribute('aria-label') ||
      el.getAttribute('placeholder') ||
      el.getAttribute('title') ||
      el.getAttribute('name') ||
      val ||
      ''
    ).replace(/\\s+/g, ' ').trim().slice(0, 80);
    const item = { index: idx, tag, role, type, label, disabled };
    if (href) item.href = href;
    if (val) item.value = val;
    if (checked !== null) item.checked = checked;
    if (expanded !== null) item.expanded = expanded;
    out.push(item);
    idx++;
    if (idx >= 80) break;
  }
  return out;
}
"""


def _download_snapshot(folder: Path) -> dict[str, float]:
    try:
        return {p.name: p.stat().st_mtime for p in folder.iterdir() if p.is_file()} if folder.is_dir() else {}
    except OSError:
        return {}


def _new_downloads(folder: Path, before: dict[str, float]) -> list[str]:
    return sorted(
        str(folder / name)
        for name, mtime in _download_snapshot(folder).items()
        if before.get(name) != mtime and not name.endswith((".crdownload", ".part", ".tmp"))
    )


def _extract_readable_text(html: str, *, max_chars: int = 6000) -> str:
    """Convert HTML to clean readable text for spoken summarization via BeautifulSoup."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "meta", "link"]):
        tag.decompose()
    raw = soup.get_text(separator="\n")
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    if len(cleaned) > max_chars:
        return cleaned[:max_chars].rstrip() + "\n... [truncated]"
    return cleaned


def _locate_target(page: Any, args: dict[str, Any]) -> Any | None:
    idx = args.get("index")
    selector = str(args.get("selector") or "").strip()
    if idx is not None:
        return page.locator(f'[{_INDEX_ATTR}="{int(idx)}"]')
    if selector:
        return page.locator(selector).first
    return None


class _BrowserSessionManager:
    """Singleton async Playwright Chromium session with persistent profile & CDP attach."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._headless: bool = False
        self._is_cdp: bool = False
        self._downloads_dir: Path = _DEFAULT_DOWNLOADS

    def _default_profile_dir(self) -> Path:
        from core.config import CONFIG_DIR

        profile_dir = CONFIG_DIR / "browser_profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        return profile_dir

    def _candidate_launch_specs(self) -> list[dict[str, Any]]:
        """Ordered browser launch specs: Brave (when installed) -> Playwright Chromium -> Chrome -> Edge."""
        specs: list[dict[str, Any]] = []
        brave_candidates = (
            os.environ.get("AYU_BROWSER_EXECUTABLE", "").strip(),
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
            str(Path(os.environ.get("LOCALAPPDATA", "")) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe"),
        )
        for cand in brave_candidates:
            if cand and Path(cand).is_file():
                specs.append({"executable_path": cand, "_label": Path(cand).name})
                break
        specs.append({"_label": "playwright-chromium"})
        specs.append({"channel": "chrome", "_label": "channel=chrome"})
        specs.append({"channel": "msedge", "_label": "channel=msedge"})
        return specs

    async def _ensure_page(
        self,
        *,
        headless: bool = False,
        cdp_url: str | None = None,
        persistent: bool = True,
        _retried: bool = False,
    ) -> Any:
        from playwright.async_api import async_playwright

        if self._context is not None:
            try:
                _ = self._context.pages
            except Exception:
                self._context = None
                self._browser = None
                self._page = None

        if self._browser is not None:
            try:
                if not self._browser.is_connected():
                    self._browser = None
                    self._context = None
                    self._page = None
            except Exception:
                self._browser = None
                self._context = None
                self._page = None

        if self._page is not None:
            try:
                if not self._page.is_closed():
                    return self._page
            except Exception:
                self._page = None

        if self._pw is None:
            from core.config import CACHE_DIR

            pw_tmp = CACHE_DIR / "playwright_tmp"
            pw_tmp.mkdir(parents=True, exist_ok=True)
            os.environ["TEMP"] = str(pw_tmp)
            os.environ["TMP"] = str(pw_tmp)
            self._pw = await async_playwright().start()

        # Optional CDP attach to an already signed-in Chrome/Edge/Brave instance
        clean_cdp = str(cdp_url or os.environ.get("AYU_BROWSER_CDP_URL") or "").strip()
        if clean_cdp and (self._browser is None or not self._browser.is_connected()):
            self._browser = await self._pw.chromium.connect_over_cdp(clean_cdp)
            self._is_cdp = True
            self._context = self._browser.contexts[0] if self._browser.contexts else await self._browser.new_context()
            pages = self._context.pages
            self._page = pages[-1] if pages else await self._context.new_page()
            return self._page

        if self._context is None:
            self._headless = bool(headless)
            specs = self._candidate_launch_specs()
            if persistent:
                profile_dir = self._default_profile_dir()
                last_err: Exception | None = None
                for spec in specs:
                    label = spec.get("_label", "chromium")
                    launch_opts = {k: v for k, v in spec.items() if k != "_label"}
                    try:
                        self._context = await self._pw.chromium.launch_persistent_context(
                            user_data_dir=str(profile_dir),
                            headless=self._headless,
                            accept_downloads=True,
                            viewport={"width": 1280, "height": 800},
                            **launch_opts,
                        )
                        logger.info("[BrowserController] Persistent session using %s.", label)
                        last_err = None
                        break
                    except Exception as exc:
                        last_err = exc
                        continue
                if self._context is None and last_err is not None:
                    raise last_err
            else:
                last_err = None
                for spec in specs:
                    label = spec.get("_label", "chromium")
                    launch_opts = {k: v for k, v in spec.items() if k != "_label"}
                    try:
                        self._browser = await self._pw.chromium.launch(
                            headless=self._headless,
                            **launch_opts,
                        )
                        logger.info("[BrowserController] Ephemeral session using %s.", label)
                        last_err = None
                        break
                    except Exception as exc:
                        last_err = exc
                        continue
                if self._browser is None and last_err is not None:
                    raise last_err
                self._context = await self._browser.new_context(
                    accept_downloads=True,
                    viewport={"width": 1280, "height": 800},
                )

        try:
            pages = self._context.pages
            self._page = pages[-1] if pages else await self._context.new_page()
        except Exception:
            if _retried:
                raise
            # Stale/closed context — reset and re-launch once cleanly.
            self._page = None
            self._context = None
            self._browser = None
            return await self._ensure_page(
                headless=headless,
                cdp_url=cdp_url,
                persistent=persistent,
                _retried=True,
            )
        return self._page

    async def execute(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            if action == "close":
                return await self._close_locked()

            headless = bool(args.get("headless", False))
            persistent = bool(args.get("persistent", True))
            cdp_url = args.get("cdp_url")
            page = await self._ensure_page(headless=headless, cdp_url=cdp_url, persistent=persistent)

            if action in ("open", "navigate"):
                url = str(args.get("url") or "").strip()
                if not url:
                    return {"success": False, "error": "url is required", "output": "Error: url is required."}
                if "://" not in url and not url.startswith(("data:", "about:", "file:")):
                    url = "https://" + url
                before = _download_snapshot(self._downloads_dir)
                await page.goto(url, wait_until="domcontentloaded", timeout=int(args.get("timeout_ms", 25000)))
                title = await page.title()
                items = await page.evaluate(_INDEX_ELEMENTS_JS)
                added = _new_downloads(self._downloads_dir, before)
                return {
                    "success": True,
                    "url": page.url,
                    "title": title,
                    "elements": items,
                    "new_downloads": added,
                    "output": self._format_snapshot(page.url, title, items),
                }

            if action == "snapshot":
                title = await page.title()
                items = await page.evaluate(_INDEX_ELEMENTS_JS)
                return {
                    "success": True,
                    "url": page.url,
                    "title": title,
                    "elements": items,
                    "output": self._format_snapshot(page.url, title, items),
                }

            if action == "extract_text":
                html = await page.content()
                max_chars = int(args.get("max_chars", 6000) or 6000)
                text = _extract_readable_text(html, max_chars=max_chars)
                title = await page.title()
                return {
                    "success": True,
                    "url": page.url,
                    "title": title,
                    "text": text,
                    "output": f"Page: {title} ({page.url})\n\n{text}",
                }

            if action == "get_dropdown_options":
                loc = _locate_target(page, args)
                if loc is None:
                    return {"success": False, "error": "index or selector is required", "output": "Provide element index or selector."}
                options = await loc.evaluate(
                    """el => Array.from(el.options || []).map((o, i) => ({
                        index: i, value: o.value, label: (o.text || '').trim(), selected: Boolean(o.selected)
                    }))"""
                )
                lines = [
                    f"[{o['index']}] {'* ' if o['selected'] else ''}{o['label']} (value={o['value']!r})"
                    for o in options
                ]
                return {"success": True, "options": options, "output": "\n".join(lines) or "(no dropdown options)"}

            if action == "select_dropdown_option":
                loc = _locate_target(page, args)
                if loc is None:
                    return {"success": False, "error": "index or selector is required", "output": "Provide element index or selector."}
                if args.get("value") is not None:
                    chosen = await loc.select_option(value=str(args["value"]))
                elif args.get("label") is not None:
                    chosen = await loc.select_option(label=str(args["label"]))
                elif args.get("option_index") is not None:
                    chosen = await loc.select_option(index=int(args["option_index"]))
                else:
                    return {"success": False, "error": "Provide value, label, or option_index."}
                return {"success": True, "selected": chosen, "output": f"Selected dropdown option: {chosen}."}

            if action == "scroll_to_text":
                text = str(args.get("text") or "").strip()
                if not text:
                    return {"success": False, "error": "text is required", "output": "Provide text to scroll to."}
                loc = page.get_by_text(text, exact=False).first
                await loc.scroll_into_view_if_needed(timeout=int(args.get("timeout_ms", 8000)))
                items = await page.evaluate(_INDEX_ELEMENTS_JS)
                return {"success": True, "elements": items, "output": f"Scrolled to '{text}'.\n" + self._format_elements(items)}

            if action == "click":
                loc = _locate_target(page, args)
                if loc is None:
                    return {"success": False, "error": "index or selector is required", "output": "Provide element index or selector."}
                before = _download_snapshot(self._downloads_dir)
                await loc.click(timeout=int(args.get("timeout_ms", 10000)))
                await page.wait_for_timeout(300)
                title = await page.title()
                items = await page.evaluate(_INDEX_ELEMENTS_JS)
                added = _new_downloads(self._downloads_dir, before)
                return {
                    "success": True,
                    "url": page.url,
                    "title": title,
                    "elements": items,
                    "new_downloads": added,
                    "output": f"Clicked element. Now on '{title}' ({page.url}).\n" + self._format_elements(items),
                }

            if action == "type":
                loc = _locate_target(page, args)
                if loc is None:
                    return {"success": False, "error": "index or selector is required", "output": "Provide element index or selector."}
                text = str(args.get("text") or "")
                submit = bool(args.get("submit", False))
                await loc.fill(text, timeout=int(args.get("timeout_ms", 10000)))
                if submit:
                    await loc.press("Enter")
                    await page.wait_for_timeout(400)
                return {"success": True, "url": page.url, "output": f"Typed {len(text)} character(s)" + (" and pressed Enter." if submit else ".")}

            if action == "press":
                key = str(args.get("key") or "Enter")
                await page.keyboard.press(key)
                await page.wait_for_timeout(200)
                return {"success": True, "output": f"Pressed browser key: {key}."}

            if action == "scroll":
                direction = str(args.get("direction") or "down").strip().lower()
                amount = int(args.get("amount", 600) or 600)
                dy = -amount if direction == "up" else amount
                await page.mouse.wheel(0, dy)
                await page.wait_for_timeout(200)
                items = await page.evaluate(_INDEX_ELEMENTS_JS)
                return {"success": True, "elements": items, "output": f"Scrolled {direction} {amount}px.\n" + self._format_elements(items)}

            if action == "back":
                await page.go_back(wait_until="domcontentloaded")
                return {"success": True, "url": page.url, "output": f"Went back to {page.url}."}

            if action == "forward":
                await page.go_forward(wait_until="domcontentloaded")
                return {"success": True, "url": page.url, "output": f"Went forward to {page.url}."}

            if action == "reload":
                await page.reload(wait_until="domcontentloaded")
                return {"success": True, "url": page.url, "output": f"Reloaded {page.url}."}

            if action == "tabs":
                pages = self._context.pages
                tab_list = []
                for i, p in enumerate(pages):
                    t = await p.title()
                    tab_list.append({"index": i, "title": t, "url": p.url, "active": p == page})
                lines = [f"- [{t['index']}] {'*' if t['active'] else ' '} {t['title']} ({t['url']})" for t in tab_list]
                return {"success": True, "tabs": tab_list, "output": "\n".join(lines) or "No open tabs."}

            if action == "new_tab":
                self._page = await self._context.new_page()
                url = str(args.get("url") or "").strip()
                if url:
                    if "://" not in url and not url.startswith(("data:", "about:", "file:")):
                        url = "https://" + url
                    await self._page.goto(url, wait_until="domcontentloaded")
                return {"success": True, "url": self._page.url, "output": f"Opened new tab ({self._page.url})."}

            if action == "switch_tab":
                pages = self._context.pages
                idx = int(args.get("index", 0))
                if not (0 <= idx < len(pages)):
                    return {"success": False, "error": f"Tab index {idx} out of range (0-{len(pages) - 1})."}
                self._page = pages[idx]
                await self._page.bring_to_front()
                return {"success": True, "url": self._page.url, "output": f"Switched to tab {idx}: {self._page.url}."}

            if action == "close_tab":
                pages = self._context.pages
                idx = int(args.get("index", len(pages) - 1))
                if not (0 <= idx < len(pages)):
                    return {"success": False, "error": f"Tab index {idx} out of range."}
                target = pages[idx]
                await target.close()
                rem = self._context.pages
                self._page = rem[-1] if rem else None
                return {"success": True, "output": f"Closed tab {idx} ({len(rem)} tab(s) remaining)."}

            if action == "downloads":
                files = sorted(
                    (p for p in self._downloads_dir.iterdir() if p.is_file() and not p.name.endswith((".crdownload", ".part", ".tmp"))),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )[:10] if self._downloads_dir.is_dir() else []
                names = [str(p) for p in files]
                return {"success": True, "downloads": names, "output": "\n".join(names) or "No completed downloads found."}

            if action == "screenshot":
                save_path = args.get("save_path")
                if save_path:
                    target = Path(save_path)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    await page.screenshot(path=str(target))
                    return {"success": True, "saved_path": str(target), "output": f"Saved browser screenshot to {target}."}
                raw = await page.screenshot()
                return {"success": True, "byte_size": len(raw), "output": f"Captured browser screenshot ({len(raw)} bytes)."}

            return {
                "success": False,
                "error": (
                    f"Unknown browser_control action '{action}'. "
                    "Use: navigate, snapshot, extract_text, get_dropdown_options, select_dropdown_option, "
                    "scroll_to_text, click, type, press, scroll, back, forward, reload, tabs, new_tab, "
                    "switch_tab, close_tab, downloads, screenshot, close."
                ),
                "output": f"Unknown browser_control action: {action}",
            }

    async def _close_locked(self) -> dict[str, Any]:
        if not self._is_cdp:
            try:
                if self._context is not None:
                    await self._context.close()
            except Exception:
                pass
            try:
                if self._browser is not None:
                    await self._browser.close()
            except Exception:
                pass
        try:
            if self._pw is not None:
                await self._pw.stop()
        except Exception:
            pass
        self._page = None
        self._context = None
        self._browser = None
        self._pw = None
        self._is_cdp = False
        return {"success": True, "output": "Browser session closed."}

    @staticmethod
    def _format_elements(items: list[dict[str, Any]], limit: int = 25) -> str:
        if not items:
            return "(no visible interactive elements)"
        lines = []
        for it in items[:limit]:
            kind = it.get("role") or it.get("tag") or "el"
            lbl = it.get("label") or "(unlabeled)"
            flags = []
            if it.get("disabled"):
                flags.append("disabled")
            if it.get("checked") is True:
                flags.append("checked")
            if it.get("expanded") is True:
                flags.append("expanded")
            suffix = f" [{' '.join(flags)}]" if flags else ""
            lines.append(f"[{it['index']}] {kind}: {lbl}{suffix}")
        if len(items) > limit:
            lines.append(f"... (+{len(items) - limit} more)")
        return "\n".join(lines)

    @classmethod
    def _format_snapshot(cls, url: str, title: str, items: list[dict[str, Any]]) -> str:
        return f"Page: {title} ({url})\n{cls._format_elements(items)}"


_SESSION = _BrowserSessionManager()


async def close_browser_session() -> dict[str, Any]:
    """Best-effort shutdown helper for A.Y.U. session teardown."""
    return await _SESSION.execute("close", {})


async def browser_control_structured(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Unified async structured entrypoint for A.Y.U.'s `browser_control` voice tool."""
    action = str(args.get("action") or "snapshot").strip().lower()
    try:
        return await _SESSION.execute(action, args)
    except Exception as exc:
        logger.warning("[BrowserController] Action '%s' failed: %s", action, exc)
        return {"success": False, "error": str(exc), "output": f"browser_control error ({action}): {exc}"}


__all__ = [
    "browser_control_structured",
    "close_browser_session",
]
