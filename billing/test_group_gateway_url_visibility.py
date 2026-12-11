from django.test import TestCase
from rest_framework.test import APIClient

from billing import test_spend_caps
from billing.constants import LiteLLMKeySourceChoice
from billing.models import GroupWallet, LiteLLMKey
from billing.wallet_router import litellm_key_wallet
from feature_flags.models import FeatureFlag
from users.constants import RoleChoice
from users.models import AccessCodeGroup


class GroupGatewayURLVisibilityTests(TestCase):
    def setUp(self):
        self.owner = test_spend_caps.make_user("review-owner@example.invalid")
        self.group = AccessCodeGroup.objects.create(
            access_code="INDEPENDENT-URL", max_capacity=8, group_owner=self.owner
        )
        GroupWallet.objects.create(group=self.group)
        self.key = test_spend_caps.make_group_key(self.group, self.owner)
        self.member = test_spend_caps.make_user(
            "review-member@example.invalid", self.group
        )
        self.client = APIClient()
        FeatureFlag.objects.update_or_create(
            key="enable_litellm_wallet", defaults={"default_enabled": True}
        )

    def row(self, user, key):
        self.client.force_authenticate(user)
        response = self.client.get("/api/billing/wallets/")
        self.assertEqual(response.status_code, 200, response.data)
        return next(
            row for row in response.json()["wallets"] if row.get("refId") == str(key.pk)
        )

    def update_address(self, key, raw):
        LiteLLMKey.objects.filter(pk=key.pk).update(base_url=raw)
        key.refresh_from_db()

    def test_normal_spin_and_nrp_addresses_remain_exact_for_both_roles(self):
        for raw in (
            "https://spin.pace.gatech.edu:4000/v1",
            "https://ellm.nrp-nautilus.io/v1",
        ):
            with self.subTest(raw=raw):
                self.update_address(self.key, raw)
                for user in (self.owner, self.member):
                    row = self.row(user, self.key)
                    self.assertEqual(row["baseUrl"], raw)
                    self.assertNotIn("baseUrlRedacted", row)
                self.assertEqual(
                    litellm_key_wallet(self.key).credentials["base_url"], raw
                )

    def test_valid_custom_path_is_display_only_shortened_for_member(self):
        raw = "https://gateway.example/ordinary-tenant/v1"
        self.update_address(self.key, raw)
        member = self.row(self.member, self.key)
        owner = self.row(self.owner, self.key)
        self.assertEqual(member["baseUrl"], "https://gateway.example")
        self.assertTrue(member["baseUrlRedacted"])
        self.assertEqual(owner["baseUrl"], raw)
        self.assertNotIn("baseUrlRedacted", owner)
        self.key.refresh_from_db()
        self.assertEqual(self.key.base_url, raw)
        self.assertEqual(litellm_key_wallet(self.key).credentials["base_url"], raw)

    def test_personal_nrp_connection_address_remains_exact(self):
        key = test_spend_caps.make_personal_key(self.member)
        raw = "https://ellm.nrp-nautilus.io/v1"
        self.update_address(key, raw)
        self.assertEqual(self.row(self.member, key)["baseUrl"], raw)
        self.assertEqual(litellm_key_wallet(key).credentials["base_url"], raw)

    def test_new_personal_nrp_creation_preserves_address(self):
        raw = "https://ellm.nrp-nautilus.io/v1"
        self.client.force_authenticate(self.member)
        response = self.client.post(
            "/api/billing/wallets/litellm/",
            {"label": "NRP", "baseUrl": raw, "apiKey": "synthetic-personal-key"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.json()["baseUrl"], raw)
        self.assertNotIn("baseUrlRedacted", response.json())
        key = LiteLLMKey.objects.get(pk=response.json()["id"])
        self.assertEqual(key.base_url, raw)
        self.assertEqual(litellm_key_wallet(key).credentials["base_url"], raw)

    def test_platform_superadmin_member_keeps_original_url(self):
        raw = "https://gateway.example/private/synthetic-secret/v1?token=secret"
        self.update_address(self.key, raw)
        self.member.platform_role = RoleChoice.SUPERADMIN
        self.member.save(update_fields=["platform_role"])
        row = self.row(self.member, self.key)
        self.assertEqual(row["baseUrl"], raw)
        self.assertNotIn("baseUrlRedacted", row)

    def test_unrelated_platform_superadmin_does_not_gain_wallet_visibility(self):
        admin = test_spend_caps.make_user(
            "review-unrelated-platform-admin@example.invalid"
        )
        admin.platform_role = RoleChoice.SUPERADMIN
        admin.save(update_fields=["platform_role"])
        self.client.force_authenticate(admin)
        response = self.client.get("/api/billing/wallets/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(
            any(
                row.get("refId") == str(self.key.pk)
                for row in response.json()["wallets"]
            )
        )

    def test_unrelated_superuser_does_not_gain_wallet_visibility(self):
        admin = test_spend_caps.make_user("review-unrelated-admin@example.invalid")
        admin.is_superuser = True
        admin.save(update_fields=["is_superuser"])
        self.client.force_authenticate(admin)
        response = self.client.get("/api/billing/wallets/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(
            any(
                row.get("refId") == str(self.key.pk)
                for row in response.json()["wallets"]
            )
        )

    def test_assigned_key_response_is_unchanged_even_if_another_group_owner(self):
        assigned = LiteLLMKey.objects.create(
            label="Assigned",
            base_url="https://gateway.example/v1",
            api_key="synthetic",
            source=LiteLLMKeySourceChoice.ADMIN_USER,
            assigned_user=self.owner,
            created_by=self.member,
        )
        raw = "https://user:password@gateway.example/private/synthetic-secret/v1?token=secret"
        self.update_address(assigned, raw)
        row = self.row(self.owner, assigned)
        self.assertEqual(row["baseUrl"], raw)
        self.assertNotIn("baseUrlRedacted", row)
        self.assertEqual(litellm_key_wallet(assigned).credentials["base_url"], raw)

    def test_group_member_redaction_preserves_owner_and_dispatch(self):
        raw = (
            "https://user:password@gateway.example/private/synthetic-secret/v1"
            "?token=synthetic-query#synthetic-fragment"
        )
        self.update_address(self.key, raw)
        member = self.row(self.member, self.key)
        self.assertEqual(member["baseUrl"], "https://gateway.example")
        self.assertTrue(member["baseUrlRedacted"])
        self.assertNotIn("synthetic-", str(member))
        owner = self.row(self.owner, self.key)
        self.assertEqual(owner["baseUrl"], raw)
        self.assertNotIn("baseUrlRedacted", owner)
        self.key.refresh_from_db()
        self.assertEqual(self.key.base_url, raw)
        self.assertEqual(litellm_key_wallet(self.key).credentials["base_url"], raw)

    def test_group_member_django_superuser_keeps_original_url(self):
        raw = "https://gateway.example/private/synthetic-secret/v1?token=secret"
        self.update_address(self.key, raw)
        self.member.is_superuser = True
        self.member.save(update_fields=["is_superuser"])
        row = self.row(self.member, self.key)
        self.assertEqual(row["baseUrl"], raw)
        self.assertNotIn("baseUrlRedacted", row)

    def test_personal_owner_with_complex_url_keeps_original_wallet_response(self):
        key = test_spend_caps.make_personal_key(self.member)
        raw = "https://user:password@gateway.example/private/synthetic-secret/v1?token=secret"
        self.update_address(key, raw)
        row = self.row(self.member, key)
        self.assertEqual(row["baseUrl"], raw)
        self.assertNotIn("baseUrlRedacted", row)
        self.assertEqual(litellm_key_wallet(key).credentials["base_url"], raw)

    def test_assigned_individual_recipient_keeps_existing_url_response(self):
        assigned = LiteLLMKey.objects.create(
            label="Assigned",
            base_url="https://gateway.example/v1",
            api_key="synthetic",
            source=LiteLLMKeySourceChoice.ADMIN_USER,
            assigned_user=self.member,
            created_by=self.owner,
        )
        raw = "https://user:password@gateway.example/private/synthetic-secret/v1?token=secret"
        self.update_address(assigned, raw)
        row = self.row(self.member, assigned)
        self.assertEqual(row["baseUrl"], raw)
        self.assertNotIn("baseUrlRedacted", row)
        self.assertEqual(litellm_key_wallet(assigned).credentials["base_url"], raw)

    def test_ambiguous_double_encoded_and_zone_urls_fail_closed(self):
        for raw in (
            "https://user%253Asyntheticsecret%2540gateway.example/v1",
            "https://[fe80::1%25eth0]:8080/v1",
        ):
            with self.subTest(raw=raw):
                self.update_address(self.key, raw)
                row = self.row(self.member, self.key)
                self.assertEqual(row["baseUrl"], "")
                self.assertTrue(row["baseUrlRedacted"])
                self.assertEqual(
                    litellm_key_wallet(self.key).credentials["base_url"], raw
                )

    def test_encoded_legacy_authority_is_not_echoed(self):
        raw = "https://user%3Asyntheticsecret%40gateway.example/v1"
        self.update_address(self.key, raw)
        row = self.row(self.member, self.key)
        self.assertEqual(row["baseUrl"], "")
        self.assertTrue(row["baseUrlRedacted"])
        self.assertNotIn("syntheticsecret", str(row))

    def test_malformed_control_characters_fail_closed(self):
        from billing.gateway_url_display import _restricted_url_label

        for codepoint in (*range(32), 127):
            with self.subTest(codepoint=codepoint):
                raw = f"https://example{chr(codepoint)}synthetic-secret.invalid/v1"
                self.assertEqual(_restricted_url_label(raw), "")

    def test_unicode_hostname_controls_fail_closed_for_group_members(self):
        for codepoint in (0x0080, 0x009F, 0x200B, 0x202E, 0x2066, 0xFEFF):
            with self.subTest(codepoint=codepoint):
                raw = f"https://visible{chr(codepoint)}synthetic-secret.invalid/v1"
                self.update_address(self.key, raw)
                member = self.row(self.member, self.key)
                self.assertEqual(member["baseUrl"], "")
                self.assertTrue(member["baseUrlRedacted"])
                self.assertNotIn("synthetic-secret", str(member))
                self.assertEqual(self.row(self.owner, self.key)["baseUrl"], raw)
                self.assertEqual(
                    litellm_key_wallet(self.key).credentials["base_url"], raw
                )

    def test_legitimate_internationalized_group_gateway_addresses_remain(self):
        # The Persian example includes a context-valid zero-width non-joiner.
        for raw in (
            "https://bücher.example/v1",
            "https://مثال.إختبار/v1",
            "https://نامه‌ای.ir/v1",
            "https://क्‍ष.example/v1",
            "https://xn--bcher-kva.example/v1",
        ):
            with self.subTest(raw=raw):
                self.update_address(self.key, raw)
                member = self.row(self.member, self.key)
                self.assertEqual(member["baseUrl"], raw)
                self.assertNotIn("baseUrlRedacted", member)
                self.assertEqual(
                    litellm_key_wallet(self.key).credentials["base_url"], raw
                )

    def test_invalid_contextual_joiners_fail_closed(self):
        from billing.gateway_url_display import _restricted_url_label

        for joiner in ("\u200c", "\u200d"):
            with self.subTest(joiner=repr(joiner)):
                self.assertEqual(
                    _restricted_url_label(f"https://a{joiner}b.example/v1"), ""
                )

    def test_unsupported_invisible_host_codepoints_fail_closed(self):
        from billing.gateway_url_display import _restricted_url_label

        # IDNA rejects these non-Cf characters even though they can look blank.
        for codepoint in (0x034F, 0x3164, 0xFE0F, 0xD800):
            with self.subTest(codepoint=hex(codepoint)):
                raw = f"https://visible{chr(codepoint)}example.invalid/v1"
                self.assertEqual(_restricted_url_label(raw), "")

    def test_unsupported_invisible_names_are_hidden_only_for_members(self):
        for codepoint in (0x034F, 0x3164, 0xFE0F):
            with self.subTest(codepoint=hex(codepoint)):
                raw = f"https://visible{chr(codepoint)}example.invalid/v1"
                self.update_address(self.key, raw)
                member = self.row(self.member, self.key)
                self.assertEqual(member["baseUrl"], "")
                self.assertTrue(member["baseUrlRedacted"])
                self.assertEqual(self.row(self.owner, self.key)["baseUrl"], raw)
                self.assertEqual(litellm_key_wallet(self.key).credentials["base_url"], raw)

    def test_standard_ipv6_and_idns_keep_original_labels(self):
        from billing.gateway_url_display import _restricted_url_label

        for raw in (
            "http://[::1]:8000/v1",
            "https://[2001:db8::1234]:8443/v1",
            "https://bücher.example/v1",
            "https://نامه‌ای.ir/v1",
            "https://क्‍ष.example/v1",
            "https://xn--bcher-kva.example/v1",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(_restricted_url_label(raw), raw)

    def test_all_unicode_control_and_non_joiner_format_characters_fail_closed(self):
        import unicodedata

        from billing.gateway_url_display import _restricted_url_label

        for codepoint in range(0x110000):
            char = chr(codepoint)
            category = unicodedata.category(char)
            if category != "Cc" and not (
                category == "Cf" and char not in ("\u200c", "\u200d")
            ):
                continue
            with self.subTest(codepoint=hex(codepoint), category=category):
                self.assertEqual(
                    _restricted_url_label(f"https://a{char}b.example/v1"), ""
                )
