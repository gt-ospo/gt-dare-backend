"""Preserve legacy exports when the optional package is installed."""
from importlib.util import find_spec

if find_spec("syftbox_connect") is None:
    __all__ = []
else:
    from syftbox.services.http_client import HttpClient
    from syftbox.services.syftbox_auth_service import SyftBoxAuthService
    from syftbox.services.syftbox_file_service import SyftBoxFileService
    from syftbox.services.syftbox_permission_service import \
        SyftBoxPermissionService

    __all__ = [
        "SyftBoxAuthService",
        "SyftBoxFileService",
        "SyftBoxPermissionService",
        "HttpClient",
    ]
