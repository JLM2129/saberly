from apps.preguntas.models import Pregunta


def contar_preguntas_sin_contexto():
    """
    Cuenta preguntas sin contexto. Solo lectura.

    No se asignan contextos automáticamente: una pregunta sin contexto
    permanece así hasta que un responsable de contenido asigne uno pertinente.
    """
    return Pregunta.objects.filter(contexto__isnull=True).count()
