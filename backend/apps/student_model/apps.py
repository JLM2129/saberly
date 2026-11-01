from django.apps import AppConfig


class StudentModelConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.student_model'
    verbose_name = 'Modelo de aprendizaje del estudiante'