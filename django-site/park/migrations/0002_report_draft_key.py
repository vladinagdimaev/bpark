from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("park", "0001_initial")]
    operations = [
        migrations.AddField(
            model_name="report", name="draft_key",
            field=models.UUIDField(editable=False, null=True, unique=True),
        ),
    ]
