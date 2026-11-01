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


class Migration(migrations.Migration):
    dependencies = [
        ('preguntas', '0011_revalidate_mapping_constraint'),
        ('student_model', '0002_error_diagnosis'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='learningobservation',
            name='diagnosis_processing_status',
            field=models.CharField(
                choices=[
                    ('not_required', 'No requiere diagnóstico'),
                    ('pending', 'Pendiente de procesamiento'),
                    ('completed', 'Procesado'),
                    ('failed', 'Falló; requiere recuperación'),
                ],
                default='not_required',
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='learningobservation',
            name='diagnosis_processing_attempts',
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='learningobservation',
            name='diagnosis_last_attempt_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='learningobservation',
            name='diagnosis_last_error',
            field=models.CharField(blank=True, max_length=300),
        ),
        migrations.AddConstraint(
            model_name='learningobservation',
            constraint=models.CheckConstraint(
                condition=models.Q(diagnosis_processing_status__in=[
                    'not_required', 'pending', 'completed', 'failed',
                ]),
                name='learning_observation_diagnosis_processing_status_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='errordiagnosis',
            constraint=models.CheckConstraint(
                condition=models.Q(error_type__in=ERROR_TYPES),
                name='error_diagnosis_type_in_taxonomy',
            ),
        ),
        migrations.AddConstraint(
            model_name='errordiagnosis',
            constraint=models.CheckConstraint(
                condition=models.Q(status__in=['pending', 'confirmed', 'refuted']),
                name='error_diagnosis_status_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='errordiagnosis',
            constraint=models.CheckConstraint(
                condition=models.Q(source='validated_option_mapping'),
                name='error_diagnosis_source_valid',
            ),
        ),
        migrations.CreateModel(
            name='ErrorDiagnosisReviewEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('previous_status', models.CharField(choices=[('pending', 'Pendiente'), ('confirmed', 'Confirmada'), ('refuted', 'Refutada')], max_length=20)),
                ('new_status', models.CharField(choices=[('pending', 'Pendiente'), ('confirmed', 'Confirmada'), ('refuted', 'Refutada')], max_length=20)),
                ('reviewed_at', models.DateTimeField(auto_now_add=True)),
                ('justification', models.CharField(max_length=500)),
                ('diagnosis', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='review_events', to='student_model.errordiagnosis')),
                ('reviewer', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='error_diagnosis_review_events', to=settings.AUTH_USER_MODEL)),
            ],
            options={'ordering': ['reviewed_at', 'id']},
        ),
        migrations.AddConstraint(
            model_name='errordiagnosisreviewevent',
            constraint=models.CheckConstraint(
                condition=models.Q(previous_status__in=['pending', 'confirmed', 'refuted']),
                name='diagnosis_review_previous_status_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='errordiagnosisreviewevent',
            constraint=models.CheckConstraint(
                condition=models.Q(new_status__in=['confirmed', 'refuted']),
                name='diagnosis_review_new_status_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='errordiagnosisreviewevent',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(previous_status='pending', new_status__in=['confirmed', 'refuted'])
                    | models.Q(previous_status='confirmed', new_status='refuted')
                    | models.Q(previous_status='refuted', new_status='confirmed')
                ),
                name='diagnosis_review_transition_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='errordiagnosisreviewevent',
            constraint=models.CheckConstraint(
                condition=~models.Q(justification=''),
                name='diagnosis_review_justification_nonempty',
            ),
        ),
    ]