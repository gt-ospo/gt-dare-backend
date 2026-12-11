"""
File field that routes to SyftBox storage per instance. With the optional
``syftbox-connect`` package installed it is re-exported from
``syftbox_connect.storage.fields``; without it only local files are available.
"""

try:
    from syftbox_connect.storage.fields import (  # noqa: F401
        DynamicStorageFieldFile,
        DynamicStorageFileField,
        logger,
    )
except ModuleNotFoundError as exc:
    if exc.name != "syftbox_connect":
        raise
    import logging

    from django.db.models import FileField
    from django.db.models.fields.files import FieldFile

    from core.storage.availability import SyftBoxUnavailableError
    from core.storage.constants import StorageBackendChoice

    logger = logging.getLogger(__name__)

    class DynamicStorageFieldFile(FieldFile):
        def _require_local_backend(self):
            # Never treat a previously SyftBox-backed row as a local file.
            backend = getattr(self.instance, "storage_backend", None)
            if str(backend) != str(StorageBackendChoice.LOCAL.value):
                raise SyftBoxUnavailableError(
                    "Non-local or unknown storage is unavailable: install syftbox-connect."
                )

        def _require_file(self):
            # Also guard cached file handles after an instance changes backend.
            self._require_local_backend()
            return super()._require_file()

        @property
        def storage(self):
            self._require_local_backend()
            return self._local_storage

        @storage.setter
        def storage(self, storage):
            self._local_storage = storage

        @property
        def url(self):
            try:
                self._require_local_backend()
            except SyftBoxUnavailableError as exc:
                # DRF and Django widgets treat a missing URL as unavailable.
                raise AttributeError("SyftBox file URL is unavailable") from exc
            return super().url

        def exists(self):
            return bool(self.name) and self.storage.exists(self.name)

    class DynamicStorageFileField(FileField):
        attr_class = DynamicStorageFieldFile
