"""Preserve legacy exports when the optional package is installed."""
from importlib.util import find_spec

if find_spec("syftbox_connect") is None:
    __all__ = []
else:
    from .auth import SyftboxAuthView

    __all__ = ["SyftboxAuthView"]
