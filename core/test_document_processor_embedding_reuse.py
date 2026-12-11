from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from core.services import document_processor
from core.services.document_embedding_profiles import GRANITE, SPIN_PROFILES
from core.services.document_processor import DocumentProcessor
from core.test_document_ingestion_map import patched_ingestion
from django.contrib.auth import get_user_model
from django.test import TestCase
from files.models import File
from users.constants import VectorDBChoice


class DocumentProcessorEmbeddingReuseTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="reuse@example.invalid",
            password="synthetic",
            vector_db=VectorDBChoice.WEAVIATE,
        )
        self.granite = File.active_objects.create(
            user=self.user,
            name="granite.txt",
            file="granite.txt",
            file_type="text/plain",
            embedding_model=GRANITE,
        )
        self.spin = File.active_objects.create(
            user=self.user,
            name="spin.txt",
            file="spin.txt",
            file_type="text/plain",
            embedding_model="embeddinggemma-2",
        )
        self.spin2 = File.active_objects.create(
            user=self.user,
            name="spin2.txt",
            file="spin2.txt",
            file_type="text/plain",
            embedding_model="Nemotron-3.5-Embed-8B",
        )
        self.default = MagicMock(name="injected-granite-embedding-service")
        self.processor = DocumentProcessor(
            openai_client=MagicMock(), embedding_service=self.default
        )
        self.observed = []

    def capture(self, processor, file, *args, **kwargs):
        self.observed.append(
            (
                file.embedding_model,
                processor.embedding_service,
                processor.embedding_dimension,
            )
        )
        return [], document_processor.PreparedDocumentMap()

    def check_sequence(self, sequence):
        with patched_ingestion(
            extra_patchers=[
                patch(
                    "core.services.document_processor.SpinDocumentEmbeddingClient",
                    side_effect=lambda **kw: SimpleNamespace(model=kw["model"]),
                ),
                patch(
                    "core.services.document_processor.get_document_vector_service",
                    return_value=MagicMock(),
                ),
                patch(
                    "core.services.document_processor.DocumentProcessor._embed_with_structure",
                    autospec=True,
                    side_effect=self.capture,
                ),
            ]
        ):
            for file in sequence:
                self.assertEqual(self.processor.create_file_embeddings(file), 0)
        for model, service, dimension in self.observed:
            if model == GRANITE:
                self.assertIs(service, self.default)
                self.assertIsNone(dimension)
            else:
                self.assertIsNot(service, self.default)
                self.assertEqual(dimension, SPIN_PROFILES[model].dimensions)
                self.assertEqual(service.embedding_client.model, model)

    def test_granite_spin_granite_and_repeated_documents(self):
        self.check_sequence(
            [self.granite, self.spin, self.spin, self.granite, self.granite]
        )

    def test_spin_granite_spin(self):
        self.check_sequence([self.spin, self.granite, self.spin])

    def test_two_spin_spaces_then_granite(self):
        self.check_sequence([self.spin, self.spin2, self.granite, self.spin])

    def test_failed_spin_then_granite_uses_injected_default(self):
        def fail_then_capture(processor, file, *args, **kwargs):
            if file == self.spin:
                raise ValueError("synthetic embed failure")
            return self.capture(processor, file, *args, **kwargs)

        with patched_ingestion(
            extra_patchers=[
                patch(
                    "core.services.document_processor.SpinDocumentEmbeddingClient",
                    side_effect=lambda **kw: SimpleNamespace(model=kw["model"]),
                ),
                patch(
                    "core.services.document_processor.get_document_vector_service",
                    return_value=MagicMock(),
                ),
                patch(
                    "core.services.document_processor.DocumentProcessor._embed_with_structure",
                    autospec=True,
                    side_effect=fail_then_capture,
                ),
            ]
        ):
            with self.assertRaises(RuntimeError):
                self.processor.create_file_embeddings(self.spin)
            self.assertEqual(self.processor.create_file_embeddings(self.granite), 0)
        self.assertIs(self.observed[0][1], self.default)
        self.assertIsNone(self.observed[0][2])

    def test_failed_spin_client_setup_then_granite_uses_injected_default(self):
        with patched_ingestion(
            extra_patchers=[
                patch(
                    "core.services.document_processor.SpinDocumentEmbeddingClient",
                    side_effect=ValueError("synthetic connection failure"),
                ),
                patch(
                    "core.services.document_processor.DocumentProcessor._embed_with_structure",
                    autospec=True,
                    side_effect=self.capture,
                ),
            ]
        ):
            with self.assertRaises(RuntimeError):
                self.processor.create_file_embeddings(self.spin)
            self.assertEqual(self.processor.create_file_embeddings(self.granite), 0)
        self.assertIs(self.observed[0][1], self.default)
        self.assertIsNone(self.observed[0][2])

    def test_constructed_default_restored_after_spin(self):
        self.processor = DocumentProcessor(openai_client=MagicMock())
        self.default = self.processor.embedding_service
        self.check_sequence([self.granite, self.spin, self.granite])

    def test_spin_client_receives_file_connection_and_identity(self):
        calls = []

        def make_client(**kw):
            calls.append(kw)
            return SimpleNamespace(model=kw["model"])

        with patched_ingestion(
            extra_patchers=[
                patch(
                    "core.services.document_processor.SpinDocumentEmbeddingClient",
                    side_effect=make_client,
                ),
                patch(
                    "core.services.document_processor.get_document_vector_service",
                    return_value=MagicMock(),
                ),
                patch(
                    "core.services.document_processor.DocumentProcessor._embed_with_structure",
                    autospec=True,
                    side_effect=self.capture,
                ),
            ]
        ):
            self.processor.create_file_embeddings(self.spin)
            self.processor.create_file_embeddings(self.spin2)
        for kwargs, file in zip(calls, [self.spin, self.spin2]):
            self.assertEqual(kwargs["user"], file.user)
            self.assertEqual(kwargs["connection_id"], file.embedding_connection_id)
            self.assertEqual(kwargs["file_id"], file.id)
            self.assertEqual(kwargs["operation_id"], file.job_id)
            self.assertEqual(kwargs["model"], file.embedding_model)
        self.assertEqual(len(calls), 2)
