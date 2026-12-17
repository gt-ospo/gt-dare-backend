from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from files.models import File, Folder


class FolderOrganizeTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="owner@example.invalid", password="synthetic", is_active=True
        )
        self.other = get_user_model().objects.create_user(
            email="other@example.invalid", password="synthetic", is_active=True
        )
        self.a = File._base_manager.create(user=self.user, file="files/a.txt", name="A")
        self.b = File._base_manager.create(user=self.user, file="files/b.txt", name="B")
        self.foreign = File._base_manager.create(
            user=self.other, file="files/f.txt", name="F"
        )
        self.src = Folder.objects.create(user=self.user, name="source")
        self.dst = Folder.objects.create(user=self.user, name="destination")
        self.keep = Folder.objects.create(user=self.user, name="keep")
        self.foreign_folder = Folder.objects.create(user=self.other, name="foreign")
        self.src.files.add(self.a, self.b)
        self.keep.files.add(self.a)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def request(self, ids=None, source="default", target=None):
        return self.client.post(
            "/api/files/organize-folders/",
            {
                "fileIds": [self.a.pk] if ids is None else ids,
                "folderId": self.dst.pk if target is None else target,
                "sourceFolderId": self.src.pk if source == "default" else source,
            },
            format="json",
        )

    def folders(self, f):
        return set(f.folders.values_list("name", flat=True))

    def test_move_keeps_other_folders_and_moves_multiple(self):
        self.assertEqual(self.request([self.a.pk, self.b.pk]).status_code, 200)
        self.assertEqual(self.folders(self.a), {"destination", "keep"})
        self.assertEqual(self.folders(self.b), {"destination"})

    def test_add_from_all_preserves_all_memberships(self):
        self.assertEqual(self.request(source=None).status_code, 200)
        self.assertEqual(self.folders(self.a), {"source", "destination", "keep"})

    def test_same_folder_is_noop(self):
        self.assertEqual(self.request(target=self.src.pk).status_code, 200)
        self.assertEqual(self.folders(self.a), {"source", "keep"})

    def test_repeat_move_does_not_remove_other_memberships(self):
        self.assertEqual(self.request().status_code, 200)
        self.assertEqual(self.request().status_code, 409)
        self.assertEqual(self.folders(self.a), {"destination", "keep"})

    def test_missing_or_foreign_file_rejects_whole_batch(self):
        for absent in (9999999, self.foreign.pk):
            self.assertEqual(self.request([self.a.pk, absent]).status_code, 404)
            self.assertEqual(self.folders(self.a), {"source", "keep"})

    def test_stale_membership_rejects_whole_batch(self):
        self.src.files.remove(self.b)
        self.assertEqual(self.request([self.a.pk, self.b.pk]).status_code, 409)
        self.assertEqual(self.folders(self.a), {"source", "keep"})
        self.assertEqual(self.folders(self.b), set())

    def test_foreign_folder_rejected(self):
        self.assertEqual(self.request(target=self.foreign_folder.pk).status_code, 404)
        self.assertEqual(self.request(source=self.foreign_folder.pk).status_code, 404)
        self.assertEqual(self.folders(self.a), {"source", "keep"})

    def test_bad_request_does_not_mutate(self):
        for data in (
            {"fileIds": [self.a.pk], "folderId": None, "sourceFolderId": self.src.pk},
            {"fileIds": [], "folderId": self.dst.pk, "sourceFolderId": None},
            {"fileIds": [self.a.pk], "folderId": self.dst.pk},
        ):
            self.assertEqual(
                self.client.post(
                    "/api/files/organize-folders/", data, format="json"
                ).status_code,
                400,
            )
        self.assertEqual(self.folders(self.a), {"source", "keep"})

    def test_legacy_add_remains_unchanged(self):
        result = self.client.post(
            "/api/files/move/",
            {"fileIds": [self.a.pk], "folderId": self.dst.pk},
            format="json",
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.folders(self.a), {"source", "destination", "keep"})

    def test_atomic_rollback_if_remove_fails(self):
        through_manager = type(self.src.files)
        with patch.object(
            through_manager, "remove", side_effect=RuntimeError("synthetic failure")
        ):
            with self.assertRaises(RuntimeError):
                self.request()
        self.assertEqual(self.folders(self.a), {"source", "keep"})

    def test_unauthenticated_request_is_rejected(self):
        self.client.force_authenticate(user=None)
        response = self.request()
        self.assertIn(response.status_code, (401, 403))
        self.assertEqual(self.folders(self.a), {"source", "keep"})

    def test_inactive_file_rejects_entire_batch(self):
        self.b.is_active = False
        self.b.save(update_fields=["is_active"])
        response = self.request([self.a.pk, self.b.pk])
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.folders(self.a), {"source", "keep"})

    def test_already_in_destination_removes_only_source(self):
        self.dst.files.add(self.a)
        self.assertEqual(self.request().status_code, 200)
        self.assertEqual(self.folders(self.a), {"destination", "keep"})
