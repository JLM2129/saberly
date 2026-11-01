import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


ERROR_TYPES = [
    'conceptual',
    'interpretation',
    'procedure_calculation',
    'concept_confusion',
    'attention',
    'unknown',
]


def invalidate_unattributed_mappings(apps, schema_editor):
    option_model = apps.get_model('preguntas', 'OpcionRespuesta')
    option_model.objects.filter(diagnostic_mapping_validated=True).update(
        diagnostic_mapping_validated=False,
    )


class Migration(migrations.Migration):
    dependencies = [
        ('preguntas', '0009_opcionrespuesta_diagnostic_mapping'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='opcionrespuesta',
            name='diagnostic_validated_by',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='validated_distractor_mappings',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='opcionrespuesta',
            name='diagnostic_validated_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='opcionrespuesta',
            name='diagnostic_validation_digest',
            field=models.CharField(blank=True, default='', max_length=64),
        ),
        migrations.RunPython(invalidate_unattributed_mappings, migrations.RunPython.noop),
        migrations.RemoveConstraint(
            model_name='opcionrespuesta',
            name='validated_distractor_mapping_has_evidence',
        ),
        migrations.AddConstraint(
            model_name='opcionrespuesta',
            constraint=models.CheckConstraint(
                condition=models.Q(diagnostic_error_type__in=[''] + ERROR_TYPES),
                name='diagnostic_mapping_category_in_taxonomy',
            ),
        ),
        migrations.AddConstraint(
            model_name='opcionrespuesta',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(
                        diagnostic_mapping_validated=False,
                        diagnostic_validated_by__isnull=True,
                        diagnostic_validated_at__isnull=True,
                        diagnostic_validation_digest='',
                    )
                    | models.Q(
                        diagnostic_mapping_validated=True,
                        es_correcta=False,
                        diagnostic_error_type__in=ERROR_TYPES,
                        diagnostic_validated_by__isnull=False,
                        diagnostic_validated_at__isnull=False,
                    ) & ~models.Q(diagnostic_rationale='')
                      & ~models.Q(diagnostic_validation_digest='')
                ),
                name='validated_distractor_mapping_has_evidence',
            ),
        ),
    ]