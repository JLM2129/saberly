import django.db.models.deletion
from django.db import migrations, models


DIMENSION_RESULTS = [
    'pending',
    'approved',
    'rejected',
    'review',
    'not_applicable',
]


class Migration(migrations.Migration):

    dependencies = [
        ('preguntas', '0012_incorporacion_pregunta_ia'),
    ]

    operations = [
        migrations.CreateModel(
            name='EvaluacionPreguntaIA',
            fields=[
                (
                    'id',
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name='ID',
                    ),
                ),
                ('evaluada_at', models.DateTimeField(auto_now_add=True)),
                (
                    'decision',
                    models.CharField(
                        choices=[
                            ('approved', 'Approved'),
                            ('rejected', 'Rejected'),
                            ('review', 'Requires review'),
                        ],
                        max_length=10,
                    ),
                ),
                (
                    'resultado_estructural',
                    models.CharField(
                        choices=[
                            ('pending', 'Pending or not evaluated'),
                            ('approved', 'Approved'),
                            ('rejected', 'Rejected'),
                            ('review', 'Uncertain or requires review'),
                            ('not_applicable', 'Not applicable'),
                        ],
                        default='pending',
                        max_length=15,
                    ),
                ),
                (
                    'resultado_determinista',
                    models.CharField(
                        choices=[
                            ('pending', 'Pending or not evaluated'),
                            ('approved', 'Approved'),
                            ('rejected', 'Rejected'),
                            ('review', 'Uncertain or requires review'),
                            ('not_applicable', 'Not applicable'),
                        ],
                        default='pending',
                        max_length=15,
                    ),
                ),
                (
                    'resultado_pedagogico',
                    models.CharField(
                        choices=[
                            ('pending', 'Pending or not evaluated'),
                            ('approved', 'Approved'),
                            ('rejected', 'Rejected'),
                            ('review', 'Uncertain or requires review'),
                            ('not_applicable', 'Not applicable'),
                        ],
                        default='pending',
                        max_length=15,
                    ),
                ),
                (
                    'resultado_curricular',
                    models.CharField(
                        choices=[
                            ('pending', 'Pending or not evaluated'),
                            ('approved', 'Approved'),
                            ('rejected', 'Rejected'),
                            ('review', 'Uncertain or requires review'),
                            ('not_applicable', 'Not applicable'),
                        ],
                        default='pending',
                        max_length=15,
                    ),
                ),
                (
                    'resultado_duplicados',
                    models.CharField(
                        choices=[
                            ('pending', 'Pending or not evaluated'),
                            ('approved', 'Approved'),
                            ('rejected', 'Rejected'),
                            ('review', 'Uncertain or requires review'),
                            ('not_applicable', 'Not applicable'),
                        ],
                        default='pending',
                        max_length=15,
                    ),
                ),
                ('resultados_detallados', models.JSONField(blank=True, default=dict)),
                ('razones_aprobacion', models.JSONField(blank=True, default=list)),
                ('razones_rechazo', models.JSONField(blank=True, default=list)),
                ('advertencias', models.JSONField(blank=True, default=list)),
                ('incertidumbres', models.JSONField(blank=True, default=list)),
                ('observaciones', models.JSONField(blank=True, default=list)),
                (
                    'calidad_policy_version',
                    models.CharField(blank=True, default='', max_length=64),
                ),
                (
                    'curricular_policy_version',
                    models.CharField(blank=True, default='', max_length=64),
                ),
                (
                    'duplicados_policy_version',
                    models.CharField(blank=True, default='', max_length=64),
                ),
                (
                    'elegibilidad_policy_version',
                    models.CharField(blank=True, default='', max_length=64),
                ),
                ('evaluator_version', models.CharField(max_length=64)),
                (
                    'content_digest',
                    models.CharField(
                        help_text=(
                            'SHA-256 hexadecimal del JSON canónico UTF-8 con '
                            'claves ordenadas y formato compacto de enunciado '
                            'y opciones IA ordenadas por ID; se conservan '
                            'exactamente los textos almacenados.'
                        ),
                        max_length=64,
                    ),
                ),
                (
                    'pregunta_ia',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='evaluaciones',
                        to='preguntas.preguntaia',
                    ),
                ),
            ],
            options={
                'verbose_name': 'Evaluación de pregunta IA',
                'verbose_name_plural': 'Evaluaciones de preguntas IA',
                'ordering': ['-evaluada_at', '-id'],
            },
        ),
        migrations.AddConstraint(
            model_name='evaluacionpreguntaia',
            constraint=models.CheckConstraint(
                condition=models.Q(decision__in=['approved', 'rejected', 'review']),
                name='eval_pregunta_ia_decision_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='evaluacionpreguntaia',
            constraint=models.CheckConstraint(
                condition=models.Q(resultado_estructural__in=DIMENSION_RESULTS),
                name='eval_pregunta_ia_estructural_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='evaluacionpreguntaia',
            constraint=models.CheckConstraint(
                condition=models.Q(resultado_determinista__in=DIMENSION_RESULTS),
                name='eval_pregunta_ia_determinista_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='evaluacionpreguntaia',
            constraint=models.CheckConstraint(
                condition=models.Q(resultado_pedagogico__in=DIMENSION_RESULTS),
                name='eval_pregunta_ia_pedagogico_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='evaluacionpreguntaia',
            constraint=models.CheckConstraint(
                condition=models.Q(resultado_curricular__in=DIMENSION_RESULTS),
                name='eval_pregunta_ia_curricular_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='evaluacionpreguntaia',
            constraint=models.CheckConstraint(
                condition=models.Q(resultado_duplicados__in=DIMENSION_RESULTS),
                name='eval_pregunta_ia_duplicados_valid',
            ),
        ),
    ]
