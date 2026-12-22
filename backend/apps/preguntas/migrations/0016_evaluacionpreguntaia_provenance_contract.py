from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('preguntas', '0015_evaluacionpreguntaia_provenance_policy_metadata'),
    ]

    operations = [
        migrations.AddField(
            model_name='evaluacionpreguntaia',
            name='provenance_contract_version',
            field=models.PositiveSmallIntegerField(
                blank=True,
                editable=False,
                null=True,
            ),
        ),
        migrations.AddConstraint(
            model_name='evaluacionpreguntaia',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(provenance_contract_version__isnull=True)
                    | (
                        models.Q(provenance_contract_version=1)
                        & (
                            (
                                models.Q(evaluator_type='human')
                                & models.Q(evaluator_user__isnull=False)
                            )
                            | (
                                models.Q(evaluator_type='ai')
                                & models.Q(evaluator_provider__regex=r'\S')
                                & models.Q(evaluator_model__regex=r'\S')
                            )
                            | (
                                models.Q(evaluator_type='deterministic')
                                & models.Q(evaluator_component__regex=r'\S')
                            )
                        )
                    )
                ),
                name='eval_pregunta_ia_provenance_contract_valid',
            ),
        ),
    ]