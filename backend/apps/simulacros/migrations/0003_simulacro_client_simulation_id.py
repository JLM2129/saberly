from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [
        ('simulacros', '0002_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='simulacro',
            name='client_simulation_id',
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name='simulacro',
            constraint=models.UniqueConstraint(
                fields=('usuario', 'client_simulation_id'),
                condition=Q(client_simulation_id__isnull=False),
                name='unique_user_client_simulation',
            ),
        ),
    ]