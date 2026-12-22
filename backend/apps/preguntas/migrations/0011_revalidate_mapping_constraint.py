from django.db import migrations, models
from django.db.models import Q


ERROR_TYPES = [
    'conceptual',
    'interpretation',
    'procedure_calculation',
    'concept_confusion',
    'attention',
    'unknown',
]


class Migration(migrations.Migration):
    dependencies = [
        ('preguntas', '0010_revalidate_diagnostic_mappings'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='opcionrespuesta',
            name='validated_distractor_mapping_has_evidence',
        ),
        migrations.AddConstraint(
            model_name='opcionrespuesta',
            constraint=models.CheckConstraint(
                condition=(
                    Q(
                        diagnostic_mapping_validated=False,
                        diagnostic_validated_by__isnull=True,
                        diagnostic_validated_at__isnull=True,
                        diagnostic_validation_digest='',
                    )
                    | (
                        Q(diagnostic_mapping_validated=True, es_correcta=False)
                        & ~Q(diagnostic_error_type='')
                        & ~Q(diagnostic_rationale='')
                        & Q(diagnostic_validated_by__isnull=False)
                        & Q(diagnostic_validated_at__isnull=False)
                        & ~Q(diagnostic_validation_digest='')
                    )
                ),
                name='validated_distractor_mapping_has_evidence',
            ),
        ),
    ]
