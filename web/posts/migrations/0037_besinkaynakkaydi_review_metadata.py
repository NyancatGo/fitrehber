# Generated for food source contribution and moderation metadata.

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('posts', '0036_besinaramaihtiyaci'),
    ]

    operations = [
        migrations.AddField(
            model_name='besinkaynakkaydi',
            name='submitted_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='besin_kaynak_katkilari', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='besinkaynakkaydi',
            name='submitted_from',
            field=models.CharField(blank=True, db_index=True, default='', max_length=20),
        ),
        migrations.AddField(
            model_name='besinkaynakkaydi',
            name='reviewed_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='besin_kaynak_incelemeleri', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='besinkaynakkaydi',
            name='reviewed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
