from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('preguntas', '0008_flashcard_debilidad'),
    ]

    operations = [
        migrations.AddField(
            model_name='opcionrespuesta',
            name='diagnostic_error_type',
            field=models.CharField(
                blank=True,
                choices=[
                    ('conceptual', 'Conceptual'),
                    ('interpretation', 'Interpretación'),
                    ('procedure_calculation', 'Procedimiento o cálculo'),
                    ('concept_confusion', 'Confusión entre conceptos'),
                    ('attention', 'Atención'),
                    ('unknown', 'No determinado'),
                ],
                default='',
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name='opcionrespuesta',
            name='diagnostic_mapping_validated',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='opcionrespuesta',
            name='diagnostic_rationale',
            field=models.TextField(blank=True),
        ),
        migrations.AddConstraint(
            model_name='opcionrespuesta',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(diagnostic_mapping_validated=False)
                    | (
                        models.Q(es_correcta=False)
                        &
                        ~models.Q(diagnostic_error_type='')
                        & ~models.Q(diagnostic_rationale='')
                    )
                ),
                name='validated_distractor_mapping_has_evidence',
            ),
        ),
    ]