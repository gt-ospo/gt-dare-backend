"""GT has already created the signup tables referenced by upstream assessments."""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase


class SignupHistoryTests(TestCase):
    def test_upstream_signup_node_reuses_gt_tables_and_relations(self):
        loader = MigrationExecutor(connection).loader
        gt = ("users", "0041_merge_gt_main")
        bridge = ("users", "0040_access_requests")
        self.assertIn(gt, loader.graph.forwards_plan(bridge))
        self.assertIn(
            bridge, loader.graph.forwards_plan(("assessments", "0001_initial"))
        )
        before = loader.project_state([gt])
        after = loader.project_state([bridge])
        for name in (
            "AccessRequest",
            "AccessRequestPolicy",
            "AccessRequestDecision",
            "AccessRequestDelivery",
        ):
            key = ("users", name.lower())
            original = before.models[key].clone()
            if name == "AccessRequestPolicy":
                original.fields["enabled"] = after.models[key].fields["enabled"]
            self.assertEqual(original, after.models[key])
        with connection.schema_editor(collect_sql=True, atomic=False) as editor:
            loader.get_migration(*bridge).apply(before, editor)
        self.assertEqual(editor.collected_sql, [])
