import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('preguntas', '0016_evaluacionpreguntaia_provenance_contract'),
        ('users', '0006_institution_membership'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='pregunta',
            name='scope',
            field=models.CharField(
                choices=[('general', 'Banco general'), ('institutional', 'Banco institucional')],
                default='general',
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name='pregunta',
            name='institution',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='questions',
                to='users.institution',
            ),
        ),
        migrations.AddField(
            model_name='pregunta',
            name='created_by',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='authored_questions',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='pregunta',
            name='institutional_status',
            field=models.CharField(
                blank=True,
                choices=[
                    ('pending', 'Pendiente'),
                    ('basic_validated', 'Validada básicamente'),
                    ('published', 'Publicada en la institución'),
                    ('rejected', 'Rechazada'),
                ],
                max_length=20,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name='pregunta',
            name='content_fingerprint',
            field=models.CharField(blank=True, default='', max_length=64),
        ),
        migrations.AddConstraint(
            model_name='pregunta',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(scope='general', institution__isnull=True)
                    | models.Q(scope='institutional', institution__isnull=False)
                ),
                name='question_scope_institution_consistent',
            ),
        ),
        migrations.AddConstraint(
            model_name='pregunta',
            constraint=models.UniqueConstraint(
                condition=models.Q(('scope', 'general'), models.Q(('content_fingerprint', ''), _negated=True)),
                fields=('content_fingerprint',),
                name='unique_general_question_fingerprint',
            ),
        ),
        migrations.AddConstraint(
            model_name='pregunta',
            constraint=models.UniqueConstraint(
                condition=models.Q(('scope', 'institutional'), models.Q(('content_fingerprint', ''), _negated=True)),
                fields=('institution', 'content_fingerprint'),
                name='unique_institution_question_fingerprint',
            ),
        ),
    ]