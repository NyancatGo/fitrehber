from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('posts', '0025_merge_0024_icerik_slug_0024_merge_20260604_0141'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='icerik',
            name='durum',
            field=models.CharField(
                choices=[
                    ('yayinda', 'Yayinda'),
                    ('incelemede', 'Incelemede'),
                    ('gizli', 'Gizli'),
                    ('arsiv', 'Arsiv'),
                ],
                db_index=True,
                default='yayinda',
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='icerik',
            name='moderasyon_notu',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AddField(
            model_name='icerik',
            name='durum_guncelleme_tarihi',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='icerik',
            name='durum_guncelleyen',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='durum_guncelledigi_icerikler',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='yorum',
            name='durum',
            field=models.CharField(
                choices=[
                    ('yayinda', 'Yayinda'),
                    ('incelemede', 'Incelemede'),
                    ('gizli', 'Gizli'),
                    ('arsiv', 'Arsiv'),
                ],
                db_index=True,
                default='yayinda',
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='yorum',
            name='moderasyon_notu',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AddField(
            model_name='yorum',
            name='durum_guncelleme_tarihi',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='yorum',
            name='durum_guncelleyen',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='durum_guncelledigi_yorumlar',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.CreateModel(
            name='AdminActionLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(
                    choices=[
                        ('user_ban_toggle', 'User ban toggle'),
                        ('user_timeout_set', 'User timeout set'),
                        ('user_timeout_clear', 'User timeout clear'),
                        ('user_deactivate', 'User deactivate'),
                        ('user_reactivate', 'User reactivate'),
                        ('content_status', 'Content status change'),
                        ('comment_status', 'Comment status change'),
                        ('taxonomy_change', 'Taxonomy change'),
                        ('security_change', 'Security change'),
                        ('export', 'Export'),
                        ('food_change', 'Food change'),
                        ('hard_delete', 'Hard delete'),
                    ],
                    db_index=True,
                    max_length=50,
                )),
                ('target_model', models.CharField(blank=True, default='', max_length=100)),
                ('target_id', models.CharField(blank=True, default='', max_length=64)),
                ('target_label', models.CharField(blank=True, default='', max_length=255)),
                ('metadata', models.JSONField(blank=True, default=dict)),
                ('ip_adresi', models.GenericIPAddressField(blank=True, null=True)),
                ('user_agent', models.TextField(blank=True, default='')),
                ('tarih', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('actor', models.ForeignKey(
                    blank=True,
                    null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name='admin_action_logs',
                    to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                'verbose_name': 'Admin action log',
                'verbose_name_plural': 'Admin action logs',
                'ordering': ['-tarih'],
                'permissions': (
                    ('access_yonetim_v2', 'Can access Yonetim V2'),
                    ('manage_yonetim_users', 'Can manage users in Yonetim V2'),
                    ('moderate_yonetim_content', 'Can moderate content in Yonetim V2'),
                    ('manage_yonetim_taxonomy', 'Can manage categories and badges in Yonetim V2'),
                    ('manage_yonetim_security', 'Can manage security in Yonetim V2'),
                    ('export_yonetim_data', 'Can export data in Yonetim V2'),
                    ('manage_yonetim_foods', 'Can manage foods in Yonetim V2'),
                    ('hard_delete_yonetim_records', 'Can hard delete records in Yonetim V2'),
                ),
                'indexes': [
                    models.Index(fields=['actor', 'tarih'], name='posts_adminlog_actor_tarih_idx'),
                    models.Index(fields=['target_model', 'target_id'], name='posts_adminlog_target_idx'),
                ],
            },
        ),
    ]
