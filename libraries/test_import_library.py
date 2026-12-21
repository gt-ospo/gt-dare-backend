from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from libraries.constants import VectorBackend
from libraries.management.commands.import_library import Command
from libraries.models import SharedLibrary


class LibraryImportDryRunTests(TestCase):
    def run_import(self, **options):
        output = StringIO()
        call_command(
            "import_library",
            library="fixture-library",
            source_url="https://source.example.invalid",
            source_class="Fixture",
            stdout=output,
            **options,
        )
        return output.getvalue()

    def assert_no_writes(self, queries):
        writes = ("INSERT", "UPDATE", "DELETE", "REPLACE")
        self.assertFalse(
            [
                query["sql"]
                for query in queries
                if query["sql"].lstrip().upper().startswith(writes)
            ]
        )

    @patch.object(Command, "_fetch_page")
    @patch("libraries.management.commands.import_library.LibraryVectorStore")
    @patch("libraries.management.commands.import_library.EmbeddingClient")
    def test_missing_library_dry_run_does_not_write(self, embedder, store, fetch):
        fetch.return_value = [{"id": "page-1", "properties": {"text": "Fixture text"}}]
        for backend in (VectorBackend.WEAVIATE, VectorBackend.PINECONE):
            with self.subTest(backend=backend), CaptureQueriesContext(
                connection
            ) as queries:
                output = self.run_import(dry_run=True, backend=backend)
            self.assert_no_writes(queries)
            self.assertIn("Would import 1", output)
            self.assertFalse(
                SharedLibrary.objects.filter(slug="fixture-library").exists()
            )
        store.assert_not_called()
        embedder.assert_not_called()

    @patch.object(Command, "_fetch_page", return_value=[])
    @patch("libraries.management.commands.import_library.LibraryVectorStore")
    @patch("libraries.management.commands.import_library.EmbeddingClient")
    def test_existing_library_dry_run_does_not_write(self, embedder, store, fetch):
        library = SharedLibrary.objects.create(
            slug="fixture-library", name="Existing", object_count=7
        )
        original = SharedLibrary.objects.values().get(pk=library.pk)
        with CaptureQueriesContext(connection) as queries:
            self.run_import(dry_run=True)
        self.assert_no_writes(queries)
        self.assertEqual(SharedLibrary.objects.values().get(pk=library.pk), original)
        store.assert_not_called()
        embedder.assert_not_called()

    @patch.object(Command, "_fetch_page")
    @patch("libraries.management.commands.import_library.LibraryVectorStore")
    def test_normal_source_vector_import_still_writes(self, store, fetch):
        library = SharedLibrary.objects.create(
            slug="fixture-library",
            name="Existing",
            backend=VectorBackend.WEAVIATE,
            dims=3,
        )
        fetch.return_value = [
            {
                "id": "page-1",
                "properties": {"text": "Fixture text"},
                "vector": [0.1, 0.2, 0.3],
            }
        ]
        self.run_import(use_source_vectors=True)
        library.refresh_from_db()
        self.assertEqual(library.object_count, 1)
        store.return_value.clear.assert_called_once()
        store.return_value.upsert.assert_called_once()
        self.assertEqual(
            store.return_value.upsert.call_args.args[0][0][1], [0.1, 0.2, 0.3]
        )
        store.return_value.close.assert_called_once()

    @patch.object(Command, "_fetch_page")
    @patch("libraries.management.commands.import_library.LibraryVectorStore")
    @patch("libraries.management.commands.import_library.EmbeddingClient")
    def test_normal_import_still_reembeds(self, embedder, store, fetch):
        library = SharedLibrary.objects.create(slug="fixture-library", name="Existing")
        fetch.return_value = [{"id": "page-1", "properties": {"text": "Fixture text"}}]
        embedder.return_value.create_batch_embeddings.return_value = [[0.1, 0.2]]
        self.run_import()
        library.refresh_from_db()
        self.assertEqual(library.object_count, 1)
        embedder.return_value.create_batch_embeddings.assert_called_once_with(
            ["Fixture text"]
        )
        store.return_value.upsert.assert_called_once()
        store.return_value.close.assert_called_once()

    @patch.object(Command, "_fetch_page", return_value=[])
    @patch("libraries.management.commands.import_library.LibraryVectorStore")
    @patch("libraries.management.commands.import_library.EmbeddingClient")
    def test_missing_library_preview_matches_normal_target(
        self, embedder, store, fetch
    ):
        for backend, container in (
            (VectorBackend.WEAVIATE, "LibraryFixtureLibrary"),
            (VectorBackend.PINECONE, "library_fixture-library"),
        ):
            with self.subTest(backend=backend):
                preview = self.run_import(dry_run=True, backend=backend)
                self.assertFalse(
                    SharedLibrary.objects.filter(slug="fixture-library").exists()
                )
                actual = self.run_import(backend=backend)
                library = SharedLibrary.objects.get(slug="fixture-library")
                expected = f"backend={backend} container={container}"
                self.assertIn(expected, preview)
                self.assertIn(expected, actual)
                self.assertEqual(library.backend, backend)
                self.assertEqual(library.namespace, "library_fixture-library")
                library.delete()
