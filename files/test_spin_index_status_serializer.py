from django.contrib.auth import get_user_model
from django.test import TestCase
from djangorestframework_camel_case.render import CamelCaseJSONRenderer

from files.api.serializers import FileSerializer
from files.models import File


class SpinIndexStatusSerializerTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="status@example.invalid", password="synthetic"
        )
        self.file = File._base_manager.create(
            user=self.user, name="example.txt", file="example.txt",
            spin_index_unavailable=True, embedding_model="embeddinggemma-2",
        )

    def test_warning_is_visible_in_api_output(self):
        import json

        wire = json.loads(CamelCaseJSONRenderer().render(FileSerializer(self.file).data))
        self.assertTrue(wire["spinIndexUnavailable"])
        self.assertEqual(wire["embeddingModel"], "embeddinggemma-2")

    def test_file_update_cannot_clear_warning_but_can_rename(self):
        serializer = FileSerializer(
            self.file, data={"spin_index_unavailable": False, "name": "renamed.txt"},
            partial=True,
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
        self.file.refresh_from_db()
        self.assertEqual(self.file.name, "renamed.txt")
        self.assertTrue(self.file.spin_index_unavailable)
