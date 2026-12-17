"""Fail safely when a persisted file needs unavailable external storage."""
from django.conf import settings

from core.storage.constants import StorageBackendChoice


class SyftBoxUnavailableError(OSError):
    """A non-local file cannot be accessed without the SyftBox package."""


def ensure_storage_available(instance):
    """Keep an external file's record when its storage implementation is absent."""
    backend = getattr(instance, "storage_backend", None)
    installed = getattr(settings, "SYFTBOX_INSTALLED", False)
    if not installed and str(backend) != str(StorageBackendChoice.LOCAL.value):
        raise SyftBoxUnavailableError(
            "Non-local or unknown storage is unavailable: install syftbox-connect."
        )
