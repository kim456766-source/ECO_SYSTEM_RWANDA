from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('iot', '0005_simulation_follow_level'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='VirtualEspWorker',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('owner', models.CharField(blank=True, max_length=80)),
                ('heartbeat_at', models.DateTimeField(blank=True, null=True)),
            ],
        ),
        migrations.CreateModel(
            name='VirtualEspNode',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('running', models.BooleanField(db_index=True, default=False)),
                ('fill_percent', models.FloatField(default=0)),
                ('fill_minutes', models.FloatField(default=30, help_text='Minutes for an empty bin to become full while running')),
                ('temperature_c', models.FloatField(default=26)),
                ('battery_percent', models.FloatField(default=90)),
                ('density', models.FloatField(default=0.6, help_text="Weight at 100 % as a fraction of the bin's max weight")),
                ('seq', models.PositiveIntegerField(default=0)),
                ('publish_now', models.BooleanField(default=False)),
                ('last_tick_at', models.DateTimeField(blank=True, null=True)),
                ('last_published_at', models.DateTimeField(blank=True, null=True)),
                ('last_error', models.CharField(blank=True, max_length=300)),
                ('device', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='virtual_esp', to='iot.iotdevice')),
                ('started_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={'abstract': False},
        ),
    ]
