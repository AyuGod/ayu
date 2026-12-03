"""
Thread-safe Windows COM / comtypes initialization guard (com_guard.py).

Prevents native access violations caused by concurrent first-time imports or
COM vtable/metaclass generation across ``pycaw`` and ``pywinauto`` on multiple
threads (e.g., main-thread audio device probing vs. background CallWatcher).
"""

from __future__ import annotations

import platform
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

COM_INIT_LOCK = threading.RLock()


@contextmanager
def com_initialized() -> Iterator[None]:
    """Ensure COM is initialized on the current Windows thread and serialize COM setup."""
    if platform.system() != "Windows":
        yield
        return

    with COM_INIT_LOCK:
        coinit_called = False
        comtypes_mod: Any = None
        try:
            import comtypes  # pyrefly: ignore[untyped-import]

            comtypes_mod = comtypes
            comtypes.CoInitialize()
            coinit_called = True
        except Exception:
            coinit_called = False

        try:
            yield
        finally:
            if coinit_called and comtypes_mod is not None:
                try:
                    comtypes_mod.CoUninitialize()
                except Exception:
                    pass

