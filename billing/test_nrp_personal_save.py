"""Personal-key API behavior with synthetic credentials and a disposable DB."""

from unittest.mock import patch

from django.forms import modelform_factory
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from billing.constants import LiteLLMKeySourceChoice
from billing.models import LiteLLMKey
from users.models import User


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
class NrpPersonalSaveTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="owner@example.test", password="synthetic"
        )
        self.other = User.objects.create_user(
            email="other@example.test", password="synthetic"
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def create(self, url):
        return self.client.post(
            reverse("billing:api:litellm-keys-list"),
            {
                "label": "test",
                "baseUrl": url,
                "apiKey": "synthetic-key",
            },
            format="json",
        )

    def key(self, url):
        return LiteLLMKey.objects.create(
            label="legacy",
            base_url=url,
            api_key="synthetic-key",
            source=LiteLLMKeySourceChoice.USER,
            owner_user=self.user,
            created_by=self.user,
        )

    def test_unsafe_nrp_creation_is_rejected_without_persisting_or_leaking_key(self):
        for url in (
            "http://ellm.nrp-nautilus.io/v1",
            "http://ELLM.NRP-NAUTILUS.IO./v1",
            "http://ellm。nrp-nautilus.io/v1",
            "https://ellm%2enrp-nautilus.io/v1",
            "https://name:synthetic-secret@ellm.nrp-nautilus.io/v1",
            "https://ellm.nrp-nautilus.io/v1?token=synthetic-secret",
            "https://ellm.nrp-nautilus.io/v1#synthetic-secret",
        ):
            with self.subTest(url=url):
                response = self.create(url)
                self.assertEqual(response.status_code, 400)
                self.assertNotIn("synthetic-key", str(response.data))
                self.assertNotIn("synthetic-secret", str(response.data))
                self.assertFalse(LiteLLMKey.objects.exists())

    def test_https_nrp_and_existing_non_nrp_gateways_still_save(self):
        urls = (
            "https://ELLM.NRP-NAUTILUS.IO.:8443/v1",
            "http://ordinary.example.test/v1",
            "https://spin.pace.gatech.edu:4000/v1",
        )
        for url in urls:
            with self.subTest(url=url):
                response = self.create(url)
                self.assertEqual(response.status_code, 201, response.data)
                self.assertNotIn("synthetic-key", str(response.data))
        self.assertTrue(
            LiteLLMKey.objects.filter(
                base_url="https://ellm.nrp-nautilus.io:8443/v1"
            ).exists()
        )
        self.assertTrue(
            LiteLLMKey.objects.filter(
                base_url="http://ordinary.example.test/v1"
            ).exists()
        )

    def test_nonpersonal_model_form_remains_unmodified(self):
        form_class = modelform_factory(
            LiteLLMKey, fields=["label", "base_url", "api_key"]
        )
        form = form_class(
            {
                "label": "group-example",
                "base_url": "http://ellm.nrp-nautilus.io/v1",
                "api_key": "synthetic-key",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_anonymous_request_cannot_create_personal_key(self):
        self.client.force_authenticate(user=None)
        self.assertIn(
            self.create("https://ellm.nrp-nautilus.io/v1").status_code, (401, 403)
        )
        self.assertFalse(LiteLLMKey.objects.exists())

    def test_legacy_unsafe_key_can_still_be_renamed_but_probe_is_blocked(self):
        key = self.key("http://ellm.nrp-nautilus.io/v1")
        response = self.client.patch(
            reverse("billing:api:litellm-keys-detail", args=[key.pk]),
            {"label": "renamed"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        key.refresh_from_db()
        self.assertEqual(key.label, "renamed")
        with patch("billing.litellm_probe.httpx.get") as get:
            response = self.client.post(
                reverse("billing:api:litellm-keys-test-saved", args=[key.pk]),
                {},
                format="json",
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["ok"])
        get.assert_not_called()

    def test_other_users_cannot_probe_or_rename_personal_key(self):
        key = self.key("http://ellm.nrp-nautilus.io/v1")
        self.client.force_authenticate(self.other)
        with patch("billing.api.views.probe_litellm_connection") as probe:
            response = self.client.post(
                reverse("billing:api:litellm-keys-test-saved", args=[key.pk]),
                {},
                format="json",
            )
        self.assertEqual(response.status_code, 404)
        probe.assert_not_called()
        response = self.client.patch(
            reverse("billing:api:litellm-keys-detail", args=[key.pk]),
            {"label": "other"},
            format="json",
        )
        self.assertEqual(response.status_code, 404)

    def test_unsaved_probe_keeps_existing_response_contract(self):
        with patch("billing.litellm_probe.httpx.get") as get:
            response = self.client.post(
                reverse("billing:api:litellm-keys-test-unsaved"),
                {
                    "baseUrl": "http://ellm.nrp-nautilus.io/v1",
                    "apiKey": "synthetic-key",
                },
                format="json",
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["ok"])
        get.assert_not_called()
