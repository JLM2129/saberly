import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('preguntas', '0011_revalidate_mapping_constraint'),
    ]

    operations = [
        migrations.CreateModel(
            name='IncorporacionPreguntaIA',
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
                ('creada_at', models.DateTimeField(auto_now_add=True)),
                (
                    'pregunta',
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='incorporacion_ia',
                        to='preguntas.pregunta',
                    ),
                ),
                (
                    'pregunta_ia',
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='incorporacion',
                        to='preguntas.preguntaia',
                    ),
                ),
            ],
            options={
                'verbose_name': 'Incorporación de pregunta IA',
                'verbose_name_plural': 'Incorporaciones de preguntas IA',
            },
        ),
    ]
