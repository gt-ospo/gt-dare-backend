"""Bridge upstream's signup migration to the existing GT signup tables.

GT's branch defines these four models in 0038/0039 and extends them in 0040.
Upstream's migration creates the same tables. This bridge is safe only when
the database has the GT history and has not already applied upstream 0040;
verify that history before release. Apply only the model-state help-text update.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("users", "0041_merge_gt_main")]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="accessrequestpolicy",
                    name="enabled",
                    field=models.BooleanField(
                        default=False,
                        help_text=(
                            "Enable access requests and administrator approval for "
                            "code-free DARE signup."
                        ),
                    ),
                ),
            ],
        ),
    ]
