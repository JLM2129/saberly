import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('preguntas', '0017_question_bank_scope'),
    ]

    operations = [
        migrations.AlterField(
            model_name='evaluacionpreguntaia',
            name='pregunta_ia',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='evaluaciones',
                to='preguntas.preguntaia',
            ),
        ),
        migrations.AddField(
            model_name='evaluacionpreguntaia',
            name='pregunta',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='evaluaciones',
                to='preguntas.pregunta',
            ),
        ),
        migrations.AddConstraint(
            model_name='evaluacionpreguntaia',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(pregunta_ia__isnull=False, pregunta__isnull=True)
                    | models.Q(pregunta_ia__isnull=True, pregunta__isnull=False)
                ),
                name='eval_pregunta_ia_exactly_one_source',
            ),
        ),
        migrations.AddField(
            model_name='preguntaia',
            name='eligibility_status',
            field=models.CharField(
                blank=True,
                choices=[
                    ('pending', 'Pendiente'),
                    ('eligible', 'Elegible'),
                    ('rejected', 'Rechazada'),
                    ('review', 'Revisión requerida'),
                ],
                max_length=16,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name='preguntaia',
            name='content_fingerprint',
            field=models.CharField(blank=True, default='', max_length=64),
        ),
        migrations.AddConstraint(
            model_name='preguntaia',
            constraint=models.UniqueConstraint(
                condition=models.Q(('content_fingerprint', ''), _negated=True),
                fields=('usuario', 'content_fingerprint'),
                name='unique_personal_ai_question_fingerprint',
            ),
        ),
        migrations.AddField(
            model_name='pregunta',
            name='eligibility_status',
            field=models.CharField(
                blank=True,
                choices=[
                    ('pending', 'Pendiente'),
                    ('eligible', 'Elegible'),
                    ('rejected', 'Rechazada'),
                    ('review', 'Revisión requerida'),
                ],
                max_length=16,
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name='incorporacionpreguntaia',
            name='pregunta_ia',
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='incorporacion',
                to='preguntas.preguntaia',
            ),
        ),
        migrations.AddField(
            model_name='incorporacionpreguntaia',
            name='pregunta_origen',
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='promocion_general',
                to='preguntas.pregunta',
            ),
        ),
        migrations.AddConstraint(
            model_name='incorporacionpreguntaia',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(pregunta_ia__isnull=False, pregunta_origen__isnull=True)
                    | models.Q(pregunta_ia__isnull=True, pregunta_origen__isnull=False)
                ),
                name='incorporation_exactly_one_source',
            ),
        ),
    ]