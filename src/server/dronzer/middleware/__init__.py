"""Middleware Package for DRONZER Server."""

from .http_middleware import register_middlewares

__all__ = ["register_middlewares"]

