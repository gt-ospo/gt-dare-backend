"""Preserve legacy exports when the optional package is installed."""
from importlib.util import find_spec

if find_spec("syftbox_connect") is None:
    __all__ = []
else:
    from syftbox.dtos import AuthTokens
    from syftbox.enums import PermissionIdentifier, PermissionPreset
    from syftbox.errors import SyftBoxException, SyftBoxErrorCode

    __all__ = [
        "SyftBoxException",
        "SyftBoxErrorCode",
        "AuthTokens",
        "PermissionIdentifier",
        "PermissionPreset",
    ]
