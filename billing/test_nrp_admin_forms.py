"""Synthetic checks of the actual admin and group-inline forms."""

from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from django.contrib import admin
from django.test import RequestFactory, TestCase, override_settings
from django.urls import path

from billing.admin import LiteLLMKeyAdmin
from billing.constants import LiteLLMKeySourceChoice
from billing.models import LiteLLMKey
from users.admin import LiteLLMCohortKeyInline
from users.models import AccessCodeGroup, User

test_admin_urlconf = ModuleType("test_admin_urlconf")
test_admin_urlconf.urlpatterns = [path("admin/", admin.site.urls)]


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
class NrpAdminFormTests(TestCase):
    def setUp(self):
        self.superuser = User.objects.create_superuser(
            email="super@example.test", password="synthetic"
        )
        self.owner = User.objects.create_user(
            email="owner@example.test", password="synthetic", is_staff=True
        )
        self.other = User.objects.create_user(
            email="other@example.test", password="synthetic", is_staff=True
        )
        self.group = AccessCodeGroup.objects.create(
            access_code="synthetic-group", max_capacity=2, group_owner=self.owner
        )
        self.model_admin = LiteLLMKeyAdmin(LiteLLMKey, admin.site)
        self.inline = LiteLLMCohortKeyInline(AccessCodeGroup, admin.site)
        self.request = RequestFactory().get("/admin/")
        self.request.user = self.superuser
        self.patcher = patch(
            "billing.admin.litellm_key_service.background_model_options",
            return_value=SimpleNamespace(
                models=[], recommended=[], error="unavailable"
            ),
        )
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def existing(self, url="http://ellm.nrp-nautilus.io/v1"):
        return LiteLLMKey.objects.create(
            label="old",
            base_url=url,
            api_key="synthetic-key",
            source=LiteLLMKeySourceChoice.ADMIN_GROUP,
            source_group=self.group,
            created_by=self.superuser,
        )

    def admin_form(self, url, instance=None, label="label", api_key="synthetic-key"):
        form_class = self.model_admin.get_form(self.request, obj=instance)
        data = {
            "label": label,
            "base_url": url,
            "api_key": api_key,
            "created_by": str(self.superuser.pk),
            "background_model": "",
            "expires_at": "",
        }
        if instance is None:
            data.update(
                {
                    "source": LiteLLMKeySourceChoice.ADMIN_GROUP,
                    "source_group": str(self.group.pk),
                }
            )
        return form_class(data=data, instance=instance)

    def test_superadmin_new_guard_and_ordinary_gateway_compatibility(self):
        for url in (
            "http://ellm.nrp-nautilus.io/v1",
            "http://ELLM.NRP-NAUTILUS.IO./v1",
            "https://user:secret@ellm.nrp-nautilus.io/v1",
            "https://ellm.nrp-nautilus.io/v1?token=secret",
        ):
            with self.subTest(url=url):
                form = self.admin_form(url)
                self.assertFalse(form.is_valid())
                self.assertIn("base_url", form.errors)
                self.assertNotIn("synthetic-key", str(form.errors))
                self.assertNotIn("secret", str(form.errors))
        for url in (
            "https://ellm.nrp-nautilus.io/v1",
            "http://ordinary.example.test/v1",
            "https://spin.pace.gatech.edu:4000/v1",
        ):
            with self.subTest(url=url):
                form = self.admin_form(url)
                self.assertTrue(form.is_valid(), form.errors)

    def test_legacy_url_unrelated_edit_preserved_but_key_replacement_blocked(self):
        key = self.existing()
        form = self.admin_form(key.base_url, instance=key, label="renamed", api_key="")
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        key.refresh_from_db()
        self.assertEqual(key.label, "renamed")
        replacement = self.admin_form(
            key.base_url,
            instance=key,
            label="renamed",
            api_key="replacement-synthetic-key",
        )
        self.assertFalse(replacement.is_valid())
        self.assertIn("base_url", replacement.errors)
        key.refresh_from_db()
        self.assertEqual(key.api_key, "synthetic-key")

    def test_other_gateways_allow_key_replacement(self):
        for url in (
            "http://ordinary.example.test/v1",
            "https://spin.pace.gatech.edu:4000/v1",
        ):
            with self.subTest(url=url):
                key = self.existing(url)
                form = self.admin_form(
                    key.base_url, instance=key, api_key="replacement-synthetic-key"
                )
                self.assertTrue(form.is_valid(), form.errors)
                form.save()
                key.refresh_from_db()
                self.assertEqual(key.api_key, "replacement-synthetic-key")

    def test_changing_url_requires_safe_nrp_and_canonicalizes(self):
        key = self.existing("https://old.example.test/v1")
        bad = self.admin_form(
            "http://ellm.nrp-nautilus.io/v1", instance=key, api_key=""
        )
        self.assertFalse(bad.is_valid())
        self.assertIn("base_url", bad.errors)
        good = self.admin_form(
            "https://ELLM.NRP-NAUTILUS.IO.:8443/v1", instance=key, api_key=""
        )
        self.assertTrue(good.is_valid(), good.errors)
        good.save()
        key.refresh_from_db()
        self.assertEqual(key.base_url, "https://ellm.nrp-nautilus.io:8443/v1")

    def test_group_owner_permissions_remain_scoped(self):
        key = self.existing()
        self.request.user = self.owner
        self.assertTrue(self.model_admin.has_change_permission(self.request, key))
        self.assertTrue(self.model_admin.has_delete_permission(self.request, key))
        self.assertFalse(self.inline.has_change_permission(self.request, self.group))
        owner_form = self.admin_form(
            key.base_url, instance=key, label="owner edit", api_key=""
        )
        self.assertTrue(owner_form.is_valid(), owner_form.errors)
        owner_form.save()
        key.refresh_from_db()
        self.assertEqual(key.label, "owner edit")
        self.request.user = self.other
        self.assertFalse(self.model_admin.has_change_permission(self.request, key))
        self.assertFalse(self.model_admin.has_delete_permission(self.request, key))
        self.request.user = self.superuser
        self.assertTrue(self.inline.has_change_permission(self.request, self.group))

    def test_group_inline_uses_guard_for_new_and_changed_urls(self):
        formset_type = self.inline.get_formset(self.request, obj=self.group)

        def submission(url):
            return formset_type(
                data={
                    "litellm_keys-TOTAL_FORMS": "1",
                    "litellm_keys-INITIAL_FORMS": "0",
                    "litellm_keys-MIN_NUM_FORMS": "0",
                    "litellm_keys-MAX_NUM_FORMS": "1000",
                    "litellm_keys-0-label": "new",
                    "litellm_keys-0-base_url": url,
                    "litellm_keys-0-api_key": "synthetic-key",
                    "litellm_keys-0-background_model": "",
                },
                instance=self.group,
                prefix="litellm_keys",
            )

        bad = submission("http://ellm.nrp-nautilus.io/v1")
        self.assertFalse(bad.is_valid())
        self.assertIn("base_url", bad.forms[0].errors)
        good = submission("https://ellm.nrp-nautilus.io/v1")
        self.assertTrue(good.is_valid(), good.errors)
        result = good.save()
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].source, LiteLLMKeySourceChoice.ADMIN_GROUP)
        self.assertEqual(result[0].created_by, self.superuser)

    def test_group_inline_legacy_edit_preserved_and_url_change_guarded(self):
        key = self.existing()
        formset_type = self.inline.get_formset(self.request, obj=self.group)

        def submission(url, replacement=""):
            return formset_type(
                data={
                    "litellm_keys-TOTAL_FORMS": "1",
                    "litellm_keys-INITIAL_FORMS": "1",
                    "litellm_keys-MIN_NUM_FORMS": "0",
                    "litellm_keys-MAX_NUM_FORMS": "1000",
                    "litellm_keys-0-id": str(key.pk),
                    "litellm_keys-0-label": "renamed",
                    "litellm_keys-0-base_url": url,
                    "litellm_keys-0-api_key": replacement,
                    "litellm_keys-0-background_model": "",
                },
                instance=self.group,
                prefix="litellm_keys",
            )

        valid = submission(key.base_url)
        self.assertTrue(valid.is_valid(), valid.errors)
        valid.save()
        key.refresh_from_db()
        self.assertEqual(key.label, "renamed")
        rotate = submission(key.base_url, "replacement-synthetic-key")
        self.assertFalse(rotate.is_valid())
        self.assertIn("base_url", rotate.forms[0].errors)
        key.refresh_from_db()
        self.assertEqual(key.api_key, "synthetic-key")
        bad = submission("http://ELLM.NRP-NAUTILUS.IO./v1")
        self.assertFalse(bad.is_valid())
        self.assertIn("base_url", bad.forms[0].errors)
        good = submission(
            "https://ellm.nrp-nautilus.io/v1", "replacement-synthetic-key"
        )
        self.assertTrue(good.is_valid(), good.errors)
        good.save()
        key.refresh_from_db()
        self.assertEqual(key.base_url, "https://ellm.nrp-nautilus.io/v1")
        self.assertEqual(key.api_key, "replacement-synthetic-key")

    @override_settings(ROOT_URLCONF=test_admin_urlconf)
    def test_superadmin_actual_add_post(self):
        self.client.force_login(self.superuser)
        url = "/admin/billing/litellmkey/add/"
        data = {
            "label": "http-test",
            "base_url": "http://ellm.nrp-nautilus.io/v1",
            "api_key": "synthetic-key",
            "source": LiteLLMKeySourceChoice.ADMIN_GROUP,
            "source_group": str(self.group.pk),
            "created_by": str(self.superuser.pk),
            "_save": "Save",
        }
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(LiteLLMKey.objects.filter(label="http-test").exists())
        self.assertContains(response, "must use HTTPS")
        data["base_url"] = "http://ordinary.example.test/v1"
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(LiteLLMKey.objects.filter(label="http-test").exists())
