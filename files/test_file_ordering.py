"""Regression tests for stable ordering of identically named files."""

from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from rest_framework.pagination import PageNumberPagination
from rest_framework.test import APITestCase

from files.api.views import FileViewSet
from files.models import File


class TwoPerPage(PageNumberPagination):
    page_size = 2


class FileTiedNamePaginationTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="tie@example.invalid", password="synthetic"
        )
        self.other = get_user_model().objects.create_user(
            email="foreign@example.invalid", password="synthetic"
        )
        self.ties = [
            File._base_manager.create(
                user=self.user, name="Same.txt", file=f"tie-{i}.txt"
            )
            for i in range(5)
        ]
        self.foreign = File._base_manager.create(
            user=self.other, name="Same.txt", file="foreign.txt"
        )
        self.deleted = File._base_manager.create(
            user=self.user, name="Same.txt", file="deleted.txt", is_deleted=True
        )
        self.first = File._base_manager.create(
            user=self.user, name="Alpha.txt", file="alpha.txt"
        )

    def test_tie_break_is_declared_on_actual_queryset(self):
        view = FileViewSet()
        view.request = SimpleNamespace(user=self.user)
        order = view.get_queryset().query.order_by
        self.assertEqual(len(order), 2)
        self.assertEqual(order[-1], "id")

    def test_ties_across_pages_preserve_name_sort_and_owner_filter(self):
        self.client.force_authenticate(self.user)
        with patch.object(FileViewSet, "pagination_class", TwoPerPage):
            pages = [self.client.get("/api/files/", {"page": n}) for n in (1, 2, 3)]
            repeat = [self.client.get("/api/files/", {"page": n}) for n in (1, 2, 3)]
        for response in pages + repeat:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data["count"], 6)
        ids = [row["id"] for page in pages for row in page.data["results"]]
        repeated = [row["id"] for page in repeat for row in page.data["results"]]
        self.assertEqual(ids, [self.first.id] + sorted(item.id for item in self.ties))
        self.assertEqual(repeated, ids)
        self.assertNotIn(self.foreign.id, ids)
        self.assertNotIn(self.deleted.id, ids)

    def test_anonymous_is_denied(self):
        self.assertEqual(self.client.get("/api/files/").status_code, 401)
