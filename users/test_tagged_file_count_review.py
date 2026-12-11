"""Synthetic ORM regression for the dashboard's tagged-file count."""

from django.contrib.auth import get_user_model
from django.test import TestCase

from files.models import File, Tag
from users.services.stats_service import get_user_stats


class TaggedFileCountTests(TestCase):
    def test_counts_distinct_active_files_for_current_user(self):
        user = get_user_model().objects.create_user(
            email="owner@example.invalid", password="synthetic"
        )
        other = get_user_model().objects.create_user(
            email="other@example.invalid", password="synthetic"
        )
        first = File.active_objects.create(
            user=user, file="files/synthetic-first.txt", name="first"
        )
        second = File.active_objects.create(
            user=user, file="files/synthetic-second.txt", name="second"
        )
        File.active_objects.create(
            user=user, file="files/synthetic-untagged.txt", name="untagged"
        )
        deleted = File._base_manager.create(
            user=user,
            file="files/synthetic-deleted.txt",
            name="deleted",
            is_deleted=True,
        )
        inactive = File._base_manager.create(
            user=user,
            file="files/synthetic-inactive.txt",
            name="inactive",
            is_active=False,
        )
        other_file = File.active_objects.create(
            user=other, file="files/synthetic-other.txt", name="other"
        )
        a = Tag.objects.create(user=user, label="synthetic-tag-a")
        b = Tag.objects.create(user=user, label="synthetic-tag-b")
        first.tags.add(a, b)
        second.tags.add(a)
        deleted.tags.add(a)
        inactive.tags.add(a)
        other_file.tags.add(a)
        stats = get_user_stats(user)
        self.assertEqual(stats["file_count"], 3)
        self.assertEqual(stats["tagged_files_count"], 2)
        self.assertEqual(stats["total_input_tokens"], 0)
        self.assertEqual(stats["total_output_tokens"], 0)
        self.assertEqual(stats["total_tokens"], 0)
        self.assertEqual(get_user_stats(other)["tagged_files_count"], 1)
