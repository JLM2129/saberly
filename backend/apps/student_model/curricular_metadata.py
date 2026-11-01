from dataclasses import dataclass

from django.db.models import F

from apps.preguntas.models import (
    Area,
    Pregunta,
    ProgresoDebilidad,
    SubArea,
)
from apps.simulacros.models import DetalleSimulacro


@dataclass(frozen=True)
class CurricularMetadataResolution:
    area: Area | None
    subarea: SubArea | None
    competencia: str | None
    reasons: dict[str, str]


def resolve_curricular_metadata(
    progreso: ProgresoDebilidad | None,
) -> CurricularMetadataResolution:
    if progreso is None:
        reason = 'No existe un progreso de debilidad para resolver.'
        return CurricularMetadataResolution(
            area=None,
            subarea=None,
            competencia=None,
            reasons={
                'area': reason,
                'subarea': reason,
                'competencia': reason,
            },
        )

    area = progreso.area
    area_reason = 'Área obtenida del progreso de debilidad.'
    weakness = progreso.debilidad.strip()
    subarea_matches = list(
        area.subareas.filter(nombre__iexact=weakness)[:2]
    )

    subarea = None
    is_area_level = weakness.casefold() == area.nombre.strip().casefold()
    if len(subarea_matches) == 1:
        subarea = subarea_matches[0]
        subarea_reason = 'Subárea identificada por coincidencia exacta dentro del área.'
    elif len(subarea_matches) > 1:
        subarea_reason = 'La debilidad coincide con varias subáreas del área.'
    elif is_area_level:
        subarea_reason = 'Debilidad general del área; no tiene subárea específica.'
    else:
        subarea_reason = 'No existe una subárea con coincidencia exacta en el área.'

    if subarea is not None:
        origin_details = DetalleSimulacro.objects.filter(
            simulacro__usuario_id=progreso.usuario_id,
            es_correcta=False,
            opcion_seleccionada__isnull=False,
            opcion_seleccionada__pregunta_id=F('pregunta_id'),
            opcion_seleccionada__es_correcta=False,
            pregunta__area_id=area.pk,
            pregunta__subarea_id=subarea.pk,
        )
        origin_reason = 'preguntas falladas de la subárea identificada'
        can_resolve_competence = True
    elif is_area_level:
        origin_details = DetalleSimulacro.objects.filter(
            simulacro__usuario_id=progreso.usuario_id,
            es_correcta=False,
            opcion_seleccionada__isnull=False,
            opcion_seleccionada__pregunta_id=F('pregunta_id'),
            opcion_seleccionada__es_correcta=False,
            pregunta__area_id=area.pk,
            pregunta__subarea__isnull=True,
        )
        origin_reason = 'preguntas falladas sin subárea de la debilidad general'
        can_resolve_competence = True
    else:
        origin_details = DetalleSimulacro.objects.none()
        origin_reason = ''
        can_resolve_competence = False

    competence_values = set(
        origin_details.values_list('pregunta__competencia', flat=True).distinct()
    )
    allowed_competences = {
        value for value, _ in Pregunta.COMPETENCIA_CHOICES
    }

    if not can_resolve_competence:
        competence = None
        competence_reason = (
            'No se puede asociar una pregunta de origen de forma específica '
            'a esta debilidad.'
        )
    elif not competence_values:
        competence = None
        competence_reason = (
            f'No hay {origin_reason} registradas para este usuario.'
        )
    elif not competence_values.issubset(allowed_competences):
        invalid_values = sorted(competence_values - allowed_competences)
        competence = None
        competence_reason = (
            'Las preguntas de origen contienen competencias fuera del catálogo: '
            f'{", ".join(invalid_values)}.'
        )
    elif len(competence_values) > 1:
        competence = None
        competence_reason = (
            'Las preguntas de origen pertinentes tienen competencias diferentes.'
        )
    else:
        competence = next(iter(competence_values))
        competence_reason = (
            f'Competencia resuelta desde {origin_reason}.'
        )

    return CurricularMetadataResolution(
        area=area,
        subarea=subarea,
        competencia=competence,
        reasons={
            'area': area_reason,
            'subarea': subarea_reason,
            'competencia': competence_reason,
        },
    )
