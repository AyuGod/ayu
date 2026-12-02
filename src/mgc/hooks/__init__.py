# mgc/hooks/__init__.py
"""
Bandit Hooks Package — Transport-Layer Auto-Instrumentation & Permission Gates.
"""

from .asgi_tap import BanditAsgiTap
from .http_tap import install_http_tap, uninstall_http_tap
from .permission_gate import PermissionGate, get_permission_gate

__all__ = [
    "BanditAsgiTap",
    "PermissionGate",
    "get_permission_gate",
    "install_http_tap",
    "uninstall_http_tap",
]


def install_all_hooks() -> None:
    """Install all available client-side transport hooks."""
    install_http_tap()


def uninstall_all_hooks() -> None:
    """Uninstall all active transport hooks."""
    uninstall_http_tap()

