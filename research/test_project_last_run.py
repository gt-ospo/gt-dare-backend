import json
from datetime import timedelta
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from djangorestframework_camel_case.render import CamelCaseJSONRenderer
from rest_framework.test import APIClient

from feature_flags.models import FeatureFlag
from research.api.serializers import ResearchProjectSerializer
from research.api.views import ResearchProjectViewSet
from research.models import ResearchAgentRun, ResearchProject, ResearchSession
from users.constants import RoleChoice


class ResearchProjectLastRunTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.user = user_model._default_manager.create_user(
            email="scholar@example.test",
            platform_role=RoleChoice.RESEARCHER,
        )
        cls.project = ResearchProject.active_objects.create(user=cls.user, title="Runs")
        cls.empty = ResearchProject.active_objects.create(
            user=cls.user, title="No runs"
        )
        cls.session = ResearchSession.active_objects.create(
            user=cls.user, project=cls.project
        )
        cls.now = timezone.now()
        ResearchProject.active_objects.filter(pk=cls.project.pk).update(
            created_at=cls.now - timedelta(days=3)
        )
        ResearchProject.active_objects.filter(pk=cls.empty.pk).update(
            created_at=cls.now - timedelta(days=2)
        )

    def queryset(self):
        view = ResearchProjectViewSet()
        view.request = SimpleNamespace(user=self.user)
        return view.get_queryset()

    def run_record(self, start=None, **fields):
        return ResearchAgentRun.active_objects.create(
            session=self.session,
            project=self.project,
            user=self.user,
            started_at=start,
            **fields,
        )

    def test_latest_visible_run_uses_same_timestamp_as_run_details(self):
        expected = self.now - timedelta(hours=2)
        self.run_record(expected)
        self.run_record(self.now - timedelta(days=1))
        self.run_record(self.now, is_active=False)
        self.run_record(self.now, is_deleted=True)

        with self.assertNumQueries(1):
            projects = list(self.queryset())
        self.assertEqual(
            [project.id for project in projects], [self.empty.id, self.project.id]
        )
        self.assertIsNone(projects[0].last_run_at)
        self.assertEqual(projects[1].last_run_at, expected)
        data = ResearchProjectSerializer(projects, many=True).data
        payload = json.loads(CamelCaseJSONRenderer().render(data))
        self.assertIsNone(payload[0]["lastRunAt"])
        self.assertEqual(parse_datetime(payload[1]["lastRunAt"]), expected)

    def test_api_summary_and_visible_run_show_the_same_start(self):
        FeatureFlag.objects.update_or_create(
            key="enable_research", defaults={"default_enabled": True}
        )
        client = APIClient()
        client.force_authenticate(self.user)
        run = self.run_record(self.now - timedelta(hours=2))
        self.run_record(self.now, is_deleted=True)
        project = client.get(f"/api/research/projects/{self.project.pk}/").json()
        self.assertEqual(len(project["runs"]), 1)
        self.assertEqual(project["lastRunAt"], project["runs"][0]["ranAt"])
        self.assertEqual(parse_datetime(project["lastRunAt"]), run.started_at)

    def test_older_run_without_start_time_uses_its_creation_time(self):
        old = self.run_record()
        self.assertEqual(
            self.queryset().get(pk=self.project.pk).last_run_at, old.created_at
        )

    def test_new_unannotated_project_serializes_a_null_read_only_timestamp(self):
        serializer = ResearchProjectSerializer(self.empty)
        self.assertIsNone(serializer.data["last_run_at"])
        self.assertTrue(serializer.fields["last_run_at"].read_only)
