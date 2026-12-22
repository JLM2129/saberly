from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('preguntas', '0018_question_evaluation_eligibility'),
    ]

    operations = [
        migrations.AddField(
            model_name='pregunta',
            name='origin',
            field=models.CharField(
                blank=True,
                choices=[
                    ('official_import', 'Importación oficial'),
                    ('teacher', 'Docente'),
                    ('ai', 'Inteligencia artificial'),
                    ('other', 'Otra fuente autorizada'),
                ],
                max_length=24,
                null=True,
            ),
        ),
        migrations.AddConstraint(
            model_name='pregunta',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(scope='general')
                    | models.Q(scope='institutional', origin='teacher', origin__isnull=False)
                ),
                name='institutional_question_teacher_origin',
            ),
        ),
    ]
