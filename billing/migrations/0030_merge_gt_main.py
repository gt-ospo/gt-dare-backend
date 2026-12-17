from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0028_transaction_usage_attempt_id"),
        ("billing", "0029_member_limit_alert"),
    ]

    operations = []
