"""Folder create responses use the same active-file count as folder lists."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from files.models import File, Folder


class FolderCreateCountTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="synthetic@example.invalid",
            password="invented-password",
            is_active=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_empty_folder_create_returns_zero_count_like_list(self):
        result = self.client.post("/api/folders/", {"name": "Empty"}, format="json")
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.data["file_count"], 0)
        self.assertEqual(result.data["user"], self.user.pk)
        listing = self.client.get("/api/folders/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["results"][0]["file_count"], 0)

    def test_uploaded_folder_count_matches_list_and_excludes_inactive_or_deleted(self):
        def fake_upload(name, files, names, user, tags):
            self.assertEqual(user.pk, self.user.pk)
            self.assertEqual(len(files), 1)
            folder = Folder.objects.create(name=name, user=user)
            active = File._base_manager.create(user=user, file="files/a.txt", name="A")
            inactive = File._base_manager.create(
                user=user, file="files/b.txt", name="B", is_active=False
            )
            deleted = File._base_manager.create(
                user=user, file="files/c.txt", name="C", is_deleted=True
            )
            folder.files.add(active, inactive, deleted)
            return folder, [active, inactive, deleted]

        upload = SimpleUploadedFile("a.txt", b"synthetic", content_type="text/plain")
        with patch(
            "files.api.views.FileUploadService.upload_folder_with_files",
            side_effect=fake_upload,
        ) as handler:
            result = self.client.post(
                "/api/folders/",
                {"name": "Uploaded", "files": upload},
                format="multipart",
            )
        handler.assert_called_once()
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.data["file_count"], 1)
        self.assertEqual(result.data["user"], self.user.pk)
        listing = self.client.get("/api/folders/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["results"][0]["file_count"], 1)
