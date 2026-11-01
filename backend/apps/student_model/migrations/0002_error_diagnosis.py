import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('preguntas', '0009_opcionrespuesta_diagnostic_mapping'),
        ('student_model', '0001_initial'),
    ]

    operations = [
        migrations.CreateModel(
            name='ErrorDiagnosis',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('error_type', models.CharField(choices=[('conceptual', 'Conceptual'), ('interpretation', 'Interpretación'), ('procedure_calculation', 'Procedimiento o cálculo'), ('concept_confusion', 'Confusión entre conceptos'), ('attention', 'Atención'), ('unknown', 'No determinado')], max_length=32)),
                ('status', models.CharField(choices=[('pending', 'Pendiente'), ('confirmed', 'Confirmada'), ('refuted', 'Refutada')], default='pending', max_length=20)),
                ('source', models.CharField(choices=[('validated_option_mapping', 'Mapeo validado de distractor')], max_length=40)),
                ('justification', models.TextField()),
                ('review_note', models.CharField(blank=True, max_length=500)),
                ('reviewed_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('observation', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='error_diagnosis', to='student_model.learningobservation')),
                ('reviewed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='reviewed_error_diagnoses', to='users.user')),
                ('source_option', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='error_diagnoses', to='preguntas.opcionrespuesta')),
            ],
            options={
                'ordering': ['-created_at', 'id'],
            },
        ),
    ]