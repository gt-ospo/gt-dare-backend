"""Regression checks for local storage when SyftBox is not installed."""
import tempfile
from pathlib import Path
from unittest import skipIf

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from core.storage.availability import SyftBoxUnavailableError
from core.storage.constants import StorageBackendChoice
from files.models import File


@skipIf(settings.SYFTBOX_INSTALLED, "requires the package-absent runtime")
class OptionalLocalStorageTests(SimpleTestCase):
    def test_remote_file_cannot_read_or_delete_same_name_local_file(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(MEDIA_ROOT=tmp):
            path = Path(tmp, "same.txt")
            path.write_text("local bytes")
            local = File(storage_backend=StorageBackendChoice.LOCAL, file="same.txt")
            with local.file.open("r") as stream:
                self.assertEqual(stream.read(), "local bytes")
            remote = File(storage_backend=StorageBackendChoice.SYFTBOX, file="same.txt")
            for action in (
                lambda: remote.file.open("r"),
                lambda: remote.file.delete(save=False),
                lambda: remote.file.path,
                lambda: remote.file.size,
                lambda: remote.delete(),
            ):
                with self.subTest(action=action), self.assertRaises(SyftBoxUnavailableError):
                    action()
            self.assertEqual(path.read_text(), "local bytes")
