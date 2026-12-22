from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('preguntas', '0013_evaluacion_pregunta_ia'),
    ]

    operations = [
        migrations.AddField(
            model_name='evaluacionpreguntaia',
            name='evaluator_type',
            field=models.CharField(
                choices=[
                    ('deterministic', 'Determinista'),
                    ('ai', 'IA'),
                    ('human', 'Humana'),
                ],
                default='ai',
                help_text='Tipo de evaluador que emitió la decisión: determinista, IA o revisión humana.',
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name='evaluacionpreguntaia',
            name='content_digest',
            field=models.CharField(
                blank=True,
                default='',
                help_text=(
                    'SHA-256 hexadecimal del JSON canónico UTF-8 con claves ordenadas '
                    'y formato compacto de enunciado y opciones IA ordenadas por ID; '
                    'se conservan exactamente los textos almacenados.'
                ),
                max_length=64,
            ),
        ),
        migrations.AddConstraint(
            model_name='evaluacionpreguntaia',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(content_digest='')
                    | models.Q(content_digest__regex=r'^[0-9A-Fa-f]{64}$')
                ),
                name='eval_pregunta_ia_content_digest_format',
            ),
        ),
        migrations.AddConstraint(
            model_name='evaluacionpreguntaia',
            constraint=models.CheckConstraint(
                condition=(
                    ~models.Q(decision='approved')
                    | (
                        models.Q(resultado_estructural='approved')
                        & models.Q(resultado_determinista='approved')
                        & models.Q(resultado_pedagogico='approved')
                        & (
                            models.Q(resultado_curricular='approved')
                            | models.Q(resultado_curricular='not_applicable')
                        )
                        & models.Q(resultado_duplicados='approved')
                    )
                ),
                name='eval_pregunta_ia_approved_decision_coherent',
            ),
        ),
        migrations.AddConstraint(
            model_name='evaluacionpreguntaia',
            constraint=models.CheckConstraint(
                condition=(
                    ~models.Q(decision='rejected')
                    | (
                        models.Q(resultado_estructural='rejected')
                        | models.Q(resultado_determinista='rejected')
                        | models.Q(resultado_pedagogico='rejected')
                        | models.Q(resultado_curricular='rejected')
                        | models.Q(resultado_duplicados='rejected')
                    )
                ),
                name='eval_pregunta_ia_rejected_decision_coherent',
            ),
        ),
    ]
