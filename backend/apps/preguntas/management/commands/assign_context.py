from django.core.management.base import BaseCommand
from django.core.management.base import BaseCommand
from apps.preguntas.services.contexto_service import contar_preguntas_sin_contexto

class Command(BaseCommand):
    help = 'Informa las preguntas sin contexto. No asigna contextos automáticamente.'

    def handle(self, *args, **options):
        sin_contexto = contar_preguntas_sin_contexto()
        self.stdout.write(
            f'Preguntas sin contexto: {sin_contexto}. '
            'La asignación debe hacerse manualmente por un responsable de contenido.'
        )
