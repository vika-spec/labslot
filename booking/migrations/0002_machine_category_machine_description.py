
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("booking", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="machine",
            name="category",
            field=models.CharField(default="General", max_length=50),
        ),
        migrations.AddField(
            model_name="machine",
            name="description",
            field=models.CharField(blank=True, max_length=200),
        ),
    ]
