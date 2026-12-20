from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0030_merge_gt_main"),
        ("billing", "0030_backfill_user_wallet_preferences"),
    ]

    operations = []
