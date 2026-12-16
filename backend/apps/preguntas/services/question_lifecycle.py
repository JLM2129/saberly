import hashlib
import json
import re
import unicodedata
from difflib import SequenceMatcher

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from apps.preguntas.models import (
    EVALUATION_DIMENSION_RESULT_CHOICES,
    EVALUATION_DECISION_CHOICES,
    Pregunta,
    PreguntaIA,
)


QUALITY_POLICY_VERSION = 'question-quality-v1'
CURRICULAR_POLICY_VERSION = 'curriculum-basic-v1'
DUPLICATE_POLICY_VERSION = 'normalized-fingerprint-v1'
ELIGIBILITY_POLICY_VERSION = 'general-eligibility-v1'


def normalize_question_text(value):
    value = unicodedata.normalize('NFKC', str(value or '')).casefold()
    value = re.sub(r'[^\w\s]', ' ', value, flags=re.UNICODE)
    return ' '.join(value.split())


def question_content(question):
    if isinstance(question, dict):
        options = question.get('opciones', [])
        area_id = question.get('area_id') or question.get('area')
        stem = question.get('enunciado', '')
    else:
        options = list(question.opciones.all())
        area_id = question.area_id
        stem = question.enunciado

    normalized_options = []
    for option in options:
        if isinstance(option, dict):
            text = option.get('texto', '')
            correct = option.get('es_correcta')
        else:
            text = option.texto
            correct = option.es_correcta
        normalized_options.append((normalize_question_text(text), bool(correct)))

    return {
        'enunciado': normalize_question_text(stem),
        'opciones': sorted(normalized_options),
    }


def content_fingerprint(question):
    serialized = json.dumps(
        question_content(question),
        ensure_ascii=False,
        sort_keys=True,
        separators=(',', ':'),
    )
    return hashlib.sha256(serialized.encode('utf-8')).hexdigest()


def question_similarity_text(question):
    if isinstance(question, dict):
        options = question.get('opciones', [])
        option_texts = [option.get('texto', '') for option in options if isinstance(option, dict)]
    else:
        option_texts = [option.texto for option in question.opciones.all()]
    return ' '.join([
        question_content(question)['enunciado'],
        *(normalize_question_text(text) for text in option_texts),
    ])


def accessible_official_questions(user, *, active_only=True):
    queryset = Pregunta.objects.all()
    if active_only:
        queryset = queryset.filter(active=True)
    general_visible = Q(scope='general', eligibility_status='eligible')
    if not user or not user.is_authenticated:
        return queryset.filter(general_visible)
    institution_ids = user.institution_memberships.values_list('institution_id', flat=True)
    return queryset.filter(
        general_visible
        | Q(
            scope='institutional',
            institutional_status='published',
            institution_id__in=institution_ids,
        )
        | Q(
            scope='institutional',
            institutional_status='published',
            eligibility_status='eligible',
            shared_outside_institution=True,
        )
    )


def evaluation_content_digest(question):
    if isinstance(question, PreguntaIA):
        options = list(question.opciones.order_by('id').values('texto', 'es_correcta'))
        source = 'ai_personal'
        metadata = {
            'area_id': question.area_id,
            'debilidad_objetivo': question.debilidad_objetivo,
            'dificultad': question.dificultad,
            'pista': question.pista,
            'ejemplo': question.ejemplo,
            'explicacion': question.explicacion,
        }
    else:
        options = list(question.opciones.order_by('orden', 'id').values('texto', 'es_correcta', 'orden'))
        source = 'institutional' if question.scope == 'institutional' else 'general'
        metadata = {
            'area_id': question.area_id,
            'subarea_id': question.subarea_id,
            'scope': question.scope,
            'origin': question.origin,
            'institution_id': question.institution_id,
            'tipo': question.tipo,
            'dificultad': question.dificultad,
            'competencia': question.competencia,
            'explicacion': question.explicacion,
            'imagen_url': question.imagen_url,
            'contexto': None,
        }
        if question.contexto_id:
            metadata['contexto'] = question.contexto.__class__.objects.filter(
                pk=question.contexto_id,
            ).values('tipo', 'titulo', 'contenido', 'url_externa').first()
    payload = {
        'source': source,
        'enunciado': question.enunciado,
        'metadata': metadata,
        'opciones': options,
    }
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(',', ':'),
    )
    return hashlib.sha256(serialized.encode('utf-8')).hexdigest()


def validate_basic_question(question, *, required_competence=False):
    if isinstance(question, dict):
        stem = question.get('enunciado')
        difficulty = question.get('dificultad')
        competence = question.get('competencia')
        explanation = question.get('explicacion')
        options = question.get('opciones')
    else:
        stem = question.enunciado
        difficulty = question.dificultad
        competence = getattr(question, 'competencia', None)
        explanation = question.explicacion
        options = list(question.opciones.all())

    errors = {}
    if not isinstance(stem, str) or not stem.strip():
        errors['enunciado'] = 'El enunciado es obligatorio.'
    if not isinstance(explanation, str) or not explanation.strip():
        errors['explicacion'] = 'La explicación es obligatoria para evaluación y elegibilidad.'
    allowed_difficulties = {value for value, _ in Pregunta.DIFICULTAD_CHOICES}
    if difficulty not in allowed_difficulties:
        errors['dificultad'] = 'Selecciona una dificultad válida.'
    allowed_competences = {value for value, _ in Pregunta.COMPETENCIA_CHOICES}
    if required_competence and competence not in allowed_competences:
        errors['competencia'] = 'Selecciona una competencia curricular válida.'
    if not isinstance(options, (list, tuple)) or len(options) != 4:
        errors['opciones'] = 'La pregunta debe tener exactamente cuatro opciones.'
    else:
        normalized = []
        correct_count = 0
        for index, option in enumerate(options):
            if isinstance(option, dict):
                text = option.get('texto')
                correct = option.get('es_correcta')
            else:
                text = option.texto
                correct = option.es_correcta
            if not isinstance(text, str) or not text.strip():
                errors[f'opciones.{index}'] = 'Cada opción debe tener texto no vacío.'
                continue
            if type(correct) is not bool:
                errors[f'opciones.{index}'] = 'Cada opción debe tener un indicador booleano de corrección.'
            elif correct:
                correct_count += 1
            normalized_text = normalize_question_text(text)
            if normalized_text in normalized:
                errors['opciones'] = 'Las opciones no pueden estar duplicadas.'
            normalized.append(normalized_text)
        if correct_count != 1:
            errors['opciones'] = 'Debe existir exactamente una respuesta correcta.'
    if errors:
        raise ValidationError(errors)
    return question


def _candidate_question_rows(scope, *, owner_id=None, institution_id=None):
    if scope == 'personal':
        return (
            ('ai', PreguntaIA.objects.filter(usuario_id=owner_id)),
            ('official', Pregunta.objects.filter(scope='general')),
        )
    if scope == 'institutional':
        return (
            ('official', Pregunta.objects.filter(
                Q(scope='general')
                | Q(scope='institutional', institution_id=institution_id)
            )),
        )
    return (('official', Pregunta.objects.filter(scope='general')),)


def find_question_duplicate(question, *, scope, owner_id=None, institution_id=None, exclude=None):
    fingerprint = content_fingerprint(question)
    similarity_text = question_similarity_text(question)
    threshold = float(getattr(settings, 'QUESTION_NEAR_DUPLICATE_THRESHOLD', 0.92))
    near_match = None

    for source_type, queryset in _candidate_question_rows(
        scope,
        owner_id=owner_id,
        institution_id=institution_id,
    ):
        for candidate in queryset.iterator():
            if exclude and source_type == exclude[0] and candidate.pk == exclude[1]:
                continue
            if content_fingerprint(candidate) == fingerprint:
                return {'code': 'DUPLICADO_EXACTO', 'similarity': 1.0}
            candidate_stem = question_content(candidate)['enunciado']
            if candidate_stem == question_content(question)['enunciado']:
                if near_match is None:
                    near_match = {'code': 'POSIBLE_DUPLICADO', 'similarity': 1.0}
                continue
            similarity = SequenceMatcher(
                None,
                similarity_text,
                question_similarity_text(candidate),
                autojunk=False,
            ).ratio()
            if similarity >= threshold and (near_match is None or similarity > near_match['similarity']):
                near_match = {'code': 'POSIBLE_DUPLICADO', 'similarity': similarity}

    if near_match:
        return near_match
    return {'code': 'PREGUNTA_NUEVA', 'similarity': 0.0}


def dimension_is_approved(value):
    allowed = {choice for choice, _ in EVALUATION_DIMENSION_RESULT_CHOICES}
    return value in allowed and value == 'approved'


def decision_is_approved(value):
    return value in {choice for choice, _ in EVALUATION_DECISION_CHOICES} and value == 'approved'


@transaction.atomic
def create_review_evaluation(source, *, reviewer, decision, dimensions, reasons, uncertainties):
    from apps.preguntas.models import EvaluacionPreguntaIA

    if not isinstance(dimensions, dict):
        raise ValidationError({'dimensiones': 'Las dimensiones deben enviarse como un objeto.'})

    if isinstance(source, PreguntaIA):
        source_kwargs = {'pregunta_ia': source}
    else:
        source_kwargs = {'pregunta': source}

    fields = {
        'resultado_estructural': dimensions.get('estructural', 'pending'),
        'resultado_determinista': dimensions.get('determinista', 'pending'),
        'resultado_pedagogico': dimensions.get('pedagogico', 'pending'),
        'resultado_curricular': dimensions.get('curricular', 'pending'),
        'resultado_duplicados': dimensions.get('duplicados', 'pending'),
    }
    for field, value in fields.items():
        if value not in {choice for choice, _ in EVALUATION_DIMENSION_RESULT_CHOICES}:
            raise ValidationError({field: 'Resultado de dimensión no válido.'})

    reason_list = reasons if isinstance(reasons, list) else [reasons] if isinstance(reasons, str) else []
    reason_list = [reason.strip() for reason in reason_list if isinstance(reason, str) and reason.strip()]
    if not reason_list:
        raise ValidationError({'razones': 'La revisión requiere al menos una justificación no vacía.'})

    if uncertainties is None:
        uncertainty_list = []
    elif isinstance(uncertainties, list):
        uncertainty_list = uncertainties
    else:
        raise ValidationError({'incertidumbres': 'Las incertidumbres deben enviarse como una lista.'})
    if any(not isinstance(item, str) or not item.strip() for item in uncertainty_list):
        raise ValidationError({'incertidumbres': 'Cada incertidumbre debe ser texto no vacío.'})
    if decision not in {choice for choice, _ in EVALUATION_DECISION_CHOICES}:
        raise ValidationError({'decision': 'Decisión no válida.'})

    duplicate_result = find_question_duplicate(
        source,
        scope='general',
        exclude=('official', source.pk) if isinstance(source, Pregunta) else None,
    )
    if duplicate_result['code'] == 'DUPLICADO_EXACTO':
        fields['resultado_duplicados'] = 'rejected'
        if decision == 'approved':
            decision = 'rejected'
    elif duplicate_result['code'] == 'POSIBLE_DUPLICADO':
        fields['resultado_duplicados'] = 'review'
        uncertainty_list = [*uncertainty_list, 'Posible duplicado; requiere comparación editorial.']
        if decision == 'approved':
            decision = 'review'

    if decision == 'approved' and uncertainty_list:
        decision = 'review'

    if decision == 'approved':
        required_dimensions = {
            'resultado_estructural': fields['resultado_estructural'],
            'resultado_determinista': fields['resultado_determinista'],
            'resultado_pedagogico': fields['resultado_pedagogico'],
            'resultado_duplicados': fields['resultado_duplicados'],
        }
        if fields['resultado_curricular'] != 'not_applicable':
            required_dimensions['resultado_curricular'] = fields['resultado_curricular']
        if any(result != 'approved' for result in required_dimensions.values()):
            raise ValidationError({
                'decision': 'No se puede aprobar con dimensiones pendientes, rechazadas o en revisión.',
            })

    evaluation = EvaluacionPreguntaIA.objects.create(
        **source_kwargs,
        decision=decision,
        **fields,
        resultados_detallados={
            'contract': 'human-question-review-v1',
            'source_type': 'ai_personal' if isinstance(source, PreguntaIA) else source.scope,
            'dimensions': fields,
            'duplicate_result': duplicate_result,
            'reason_count': len(reason_list),
        },
        razones_aprobacion=reason_list if decision == 'approved' else [],
        razones_rechazo=reason_list if decision == 'rejected' else [],
        incertidumbres=uncertainty_list,
        evaluator_type='human',
        evaluator_version='human-review-v1',
        evaluator_user=reviewer,
        evaluator_component='human_content_review',
        calidad_policy_version=QUALITY_POLICY_VERSION,
        curricular_policy_version=CURRICULAR_POLICY_VERSION,
        duplicados_policy_version=DUPLICATE_POLICY_VERSION,
        elegibilidad_policy_version=ELIGIBILITY_POLICY_VERSION,
        content_digest=evaluation_content_digest(source),
    )
    eligibility = 'eligible' if decision == 'approved' and not uncertainty_list else (
        'rejected' if decision == 'rejected' else 'review'
    )
    source.eligibility_status = eligibility
    source.content_fingerprint = content_fingerprint(source)
    source.save(update_fields=['eligibility_status', 'content_fingerprint'])
    return evaluation


def latest_current_approved_evaluation(source):
    if isinstance(source, PreguntaIA):
        evaluations = source.evaluaciones.all()
    else:
        evaluations = source.evaluaciones.all()
    evaluation = evaluations.order_by('-evaluada_at', '-id').first()
    if not evaluation or evaluation.decision != 'approved':
        return None
    if evaluation.incertidumbres:
        return None
    if evaluation.content_digest != evaluation_content_digest(source):
        return None
    return evaluation


def eligibility_failure(source):
    if getattr(source, 'eligibility_status', None) != 'eligible':
        return 'QUESTION_NOT_ELIGIBLE'
    if latest_current_approved_evaluation(source) is None:
        return 'CURRENT_APPROVED_EVALUATION_REQUIRED'
    validation = find_question_duplicate(
        source,
        scope='general',
        exclude=('official', source.pk) if isinstance(source, Pregunta) else None,
    )
    if validation['code'] == 'DUPLICADO_EXACTO':
        return 'DUPLICADO_EXACTO'
    if validation['code'] == 'POSIBLE_DUPLICADO':
        return 'POSIBLE_DUPLICADO_REQUIRES_REVIEW'
    return None
