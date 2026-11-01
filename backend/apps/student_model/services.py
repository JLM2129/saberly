import math
import logging
from collections import Counter

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from apps.preguntas.models import ERROR_DIAGNOSIS_CHOICES, OpcionRespuesta, Pregunta
from .models import ErrorDiagnosis, LearningObservation, StudentSkillState


logger = logging.getLogger(__name__)


class StudentModelService:
    MAX_DIAGNOSIS_ATTEMPTS = 5
    AID_WEIGHTS = {
        'none': 1.0,
        'hint': 0.85,
        'example': 0.7,
        'explanation': 0.55,
        'multiple': 0.6,
    }
    RECENCY_HALF_LIFE_DAYS = 60
    MIN_TREND_WINDOW = 4
    TREND_THRESHOLD = 25.0

    @classmethod
    def identify_skill(cls, area, question=None, ai_question=None):
        if question and question.subarea_id:
            return f'subarea:{question.subarea_id}', question.subarea.nombre
        if question:
            label = question.get_competencia_display()
            return f'area:{area.id}:competencia:{question.competencia}', label

        topic = ai_question.debilidad_objetivo.strip() if ai_question else ''
        subarea = area.subareas.filter(nombre__iexact=topic).first() if topic else None
        if subarea:
            return f'subarea:{subarea.id}', subarea.nombre
        topic_slug = slugify(topic) or 'general'
        return f'area:{area.id}:tema:{topic_slug}', topic or area.nombre

    @classmethod
    @transaction.atomic
    def record_simulacro_detail(cls, detail):
        if not detail.opcion_seleccionada_id:
            return None
        question = detail.pregunta
        skill_key, skill_label = cls.identify_skill(question.area, question=question)
        state, _ = StudentSkillState.objects.get_or_create(
            student=detail.simulacro.usuario,
            skill_key=skill_key,
            defaults={'skill_label': skill_label, 'area': question.area},
        )
        observation, created = LearningObservation.objects.get_or_create(
            detail_simulacro=detail,
            defaults={
                'skill_state': state,
                'source_type': 'simulacro',
                'activity_key': f'simulacro:{detail.simulacro_id}',
                'question': question,
                'is_correct': detail.es_correcta,
                'difficulty': question.dificultad,
                'aid_type': 'none',
                'observed_at': detail.simulacro.fecha_fin or timezone.now(),
            },
        )
        if created:
            cls.refresh_state(state)
        try:
            cls.process_diagnosis_for_observation(observation)
        except Exception as exc:
            observation.refresh_from_db()
            observation.diagnosis_processing_attempts += 1
            cls._set_diagnosis_processing(observation, 'failed', error=str(exc))
            logger.exception(
                'Falló el procesamiento recuperable de diagnóstico para la observación %s',
                observation.pk,
            )
        return observation

    @classmethod
    @transaction.atomic
    def process_diagnosis_for_observation(
        cls,
        observation,
        *,
        retry_failed=False,
        force=False,
        max_attempts=None,
    ):
        observation = LearningObservation.objects.select_for_update().get(pk=observation.pk)
        max_attempts = max_attempts or cls.MAX_DIAGNOSIS_ATTEMPTS
        existing_diagnosis = ErrorDiagnosis.objects.filter(observation=observation).first()
        if existing_diagnosis:
            cls._set_diagnosis_processing(observation, 'completed', error='')
            return existing_diagnosis

        if not observation.detail_simulacro_id:
            cls._set_diagnosis_processing(observation, 'not_required', error='')
            return None

        detail = observation.detail_simulacro
        selected_option = OpcionRespuesta.objects.select_for_update().filter(
            pk=detail.opcion_seleccionada_id,
        ).first()
        if observation.source_type != 'simulacro' or observation.is_correct:
            cls._set_diagnosis_processing(observation, 'not_required', error='')
            return None

        if not selected_option:
            cls._set_diagnosis_processing(observation, 'not_required', error='')
            return None

        if not selected_option.diagnostic_mapping_validated:
            cls._set_diagnosis_processing(observation, 'not_required', error='')
            return None

        if observation.diagnosis_processing_status == 'failed' and not (retry_failed or force):
            return None
        if observation.diagnosis_processing_attempts >= max_attempts and not force:
            return None

        observation.diagnosis_processing_status = 'pending'
        observation.diagnosis_processing_attempts += 1
        observation.diagnosis_last_attempt_at = timezone.now()
        observation.diagnosis_last_error = ''
        observation.save(update_fields=[
            'diagnosis_processing_status',
            'diagnosis_processing_attempts',
            'diagnosis_last_attempt_at',
            'diagnosis_last_error',
        ])

        integrity_error = None
        if detail.pregunta_id != observation.question_id:
            integrity_error = 'La pregunta de la observación no coincide con el detalle respondido.'
        elif selected_option.pregunta_id != detail.pregunta_id:
            integrity_error = 'La opción seleccionada no pertenece a la pregunta del detalle.'
        elif detail.es_correcta != selected_option.es_correcta:
            integrity_error = 'La corrección almacenada no coincide con la opción oficial.'
        elif observation.is_correct != detail.es_correcta:
            integrity_error = 'La corrección de la observación no coincide con el detalle.'

        if integrity_error:
            cls._set_diagnosis_processing(observation, 'failed', error=integrity_error)
            logger.error(
                'Integridad de respuesta inválida al procesar diagnóstico de observación %s: %s',
                observation.pk,
                integrity_error,
            )
            return None

        allowed_types = {value for value, _ in ERROR_DIAGNOSIS_CHOICES}
        if (
            not selected_option.has_validated_diagnostic_mapping
            or selected_option.diagnostic_error_type not in allowed_types
        ):
            cls._set_diagnosis_processing(
                observation,
                'failed',
                error='El mapeo marcado como validado no cumple la taxonomía o su huella de validación.',
            )
            return None

        try:
            with transaction.atomic():
                diagnosis, _ = ErrorDiagnosis.objects.get_or_create(
                    observation=observation,
                    defaults={
                        'source_option': selected_option,
                        'error_type': selected_option.diagnostic_error_type,
                        'status': 'pending',
                        'source': 'validated_option_mapping',
                        'justification': selected_option.diagnostic_rationale.strip(),
                    },
                )
        except Exception as exc:
            cls._set_diagnosis_processing(observation, 'failed', error=str(exc))
            logger.exception(
                'No se pudo registrar hipótesis diagnóstica para la observación %s',
                observation.pk,
            )
            return None

        cls._set_diagnosis_processing(observation, 'completed', error='')
        return diagnosis

    @classmethod
    def retry_diagnosis_for_observation(cls, observation, *, max_attempts=None, force=False):
        return cls.process_diagnosis_for_observation(
            observation,
            retry_failed=True,
            force=force,
            max_attempts=max_attempts,
        )

    @staticmethod
    def _set_diagnosis_processing(observation, status, error=''):
        observation.diagnosis_processing_status = status
        observation.diagnosis_last_error = (error or '')[:300]
        if status in ('pending', 'failed'):
            observation.diagnosis_last_attempt_at = timezone.now()
        if status in ('not_required', 'completed'):
            observation.diagnosis_last_error = ''
        observation.save(update_fields=[
            'diagnosis_processing_status',
            'diagnosis_last_error',
            'diagnosis_last_attempt_at',
        ])

    @classmethod
    @transaction.atomic
    def record_training_attempt(cls, attempt):
        ai_question = attempt.pregunta_ia
        area = ai_question.area
        skill_key, skill_label = cls.identify_skill(area, ai_question=ai_question)
        state, _ = StudentSkillState.objects.get_or_create(
            student=attempt.sesion.usuario,
            skill_key=skill_key,
            defaults={'skill_label': skill_label, 'area': area},
        )
        if attempt.pista_utilizada and attempt.ejemplo_utilizado:
            aid_type = 'multiple'
        elif attempt.ejemplo_utilizado:
            aid_type = 'example'
        elif attempt.pista_utilizada:
            aid_type = 'hint'
        else:
            aid_type = 'none'

        observation, created = LearningObservation.objects.get_or_create(
            training_attempt=attempt,
            defaults={
                'skill_state': state,
                'source_type': 'entrenamiento',
                'activity_key': f'entrenamiento:{attempt.sesion_id}',
                'ai_question': ai_question,
                'is_correct': attempt.es_correcta,
                'difficulty': ai_question.dificultad,
                'response_time_ms': attempt.tiempo_respuesta_ms,
                'aid_type': aid_type,
                'error_type': '',
                'observed_at': attempt.creado_at,
            },
        )
        if created:
            cls.refresh_state(state)
        return observation

    @classmethod
    def refresh_state(cls, state):
        observations = list(state.observations.order_by('observed_at', 'id'))
        count = len(observations)
        if not count:
            return state

        now = timezone.now()
        weighted_success = 0.0
        total_weight = 0.0
        raw_results = []
        difficulty_values = []
        aid_counts = Counter()
        correct_by_aid = Counter()
        response_times = []

        for item in observations:
            age_days = max(0.0, (now - item.observed_at).total_seconds() / 86400)
            recency_weight = math.pow(0.5, age_days / cls.RECENCY_HALF_LIFE_DAYS)
            aid_weight = cls.AID_WEIGHTS.get(item.aid_type, 1.0)
            weighted_success += float(item.is_correct) * aid_weight * recency_weight
            total_weight += recency_weight
            raw_results.append(bool(item.is_correct))
            difficulty_values.append({'facil': 1, 'media': 2, 'dificil': 3}.get(item.difficulty, 2))
            aid_counts[item.aid_type] += 1
            if item.is_correct:
                correct_by_aid[item.aid_type] += 1
            if item.response_time_ms is not None:
                response_times.append(item.response_time_ms)

        historical_precision = sum(raw_results) / count
        recent_results = raw_results[-5:]
        recent_precision = sum(recent_results) / len(recent_results)
        variance = sum((result - historical_precision) ** 2 for result in raw_results) / count
        consistency = max(0.0, 1.0 - 4.0 * variance)
        weighted_precision = weighted_success / total_weight if total_weight else 0.0

        difficulty_count = len({item.difficulty for item in observations})
        activity_count = len({item.activity_key for item in observations})
        difficulty_diversity = 0.65 + 0.35 * min(
            difficulty_count / 3.0, 1.0
        )
        activity_diversity = 0.7 + 0.3 * min(
            activity_count / 3.0, 1.0
        )
        autonomy_quality = sum(
            cls.AID_WEIGHTS.get(item.aid_type, 1.0) for item in observations
        ) / count
        consistency_quality = 0.75 + 0.25 * consistency
        confidence = (
            count / (count + 6.0)
            * difficulty_diversity
            * activity_diversity
            * autonomy_quality
            * consistency_quality
        )

        state.attempts_total = count
        state.correct_total = sum(raw_results)
        state.historical_precision = historical_precision * 100.0
        state.recent_precision = recent_precision * 100.0
        state.mastery_score = max(0.0, min(100.0, weighted_precision * 100.0))
        state.confidence_score = max(0.0, min(100.0, confidence * 100.0))
        state.average_difficulty = sum(difficulty_values) / count
        state.average_response_time_ms = (
            sum(response_times) / len(response_times) if response_times else None
        )
        state.aid_statistics = {
            aid: {'attempts': aid_counts[aid], 'correct': correct_by_aid[aid]}
            for aid in cls.AID_WEIGHTS
        }
        state.calculation_details = {
            'weighted_precision': round(weighted_precision * 100.0, 2),
            'consistency': round(consistency, 3),
            'difficulty_diversity': round(difficulty_diversity, 3),
            'difficulty_count': difficulty_count,
            'activity_diversity': round(activity_diversity, 3),
            'activity_count': activity_count,
            'autonomy_quality': round(autonomy_quality, 3),
            'recency_half_life_days': cls.RECENCY_HALF_LIFE_DAYS,
        }
        state.last_exposure = observations[-1].observed_at
        state.trend = cls.calculate_trend(raw_results)
        state.save()
        return state

    @classmethod
    def calculate_trend(cls, results):
        window = cls.MIN_TREND_WINDOW
        if len(results) < window * 2:
            return 'insufficient'
        previous = results[-window * 2:-window]
        recent = results[-window:]
        difference = (sum(recent) / window - sum(previous) / window) * 100.0
        previous_rate = sum(previous) / window
        recent_rate = sum(recent) / window
        if difference >= cls.TREND_THRESHOLD and previous_rate <= 0.5 and recent_rate >= 0.5:
            return 'improving'
        if difference <= -cls.TREND_THRESHOLD and previous_rate >= 0.5 and recent_rate <= 0.5:
            return 'declining'
        return 'stable'

    @staticmethod
    def evidence_status(state):
        details = state.calculation_details or {}
        count = state.attempts_total
        activity_count = details.get('activity_count', 0)
        difficulty_count = details.get('difficulty_count', 0)
        consistency = details.get('consistency', 0)
        autonomy = details.get('autonomy_quality', 0)

        if count < 4 or activity_count < 2 or autonomy < 0.55:
            return 'insufficient'
        if (
            count >= 20 and activity_count >= 4 and difficulty_count >= 2
            and autonomy >= 0.85 and consistency >= 0.75
        ):
            return 'strong'
        if (
            count >= 10 and activity_count >= 3 and difficulty_count >= 2
            and autonomy >= 0.7 and consistency >= 0.5
        ):
            return 'supported'
        return 'emerging'

    @classmethod
    def serialize_state(cls, state):
        difficulty_labels = {1: 'fácil', 2: 'media', 3: 'difícil'}
        rounded_difficulty = round(state.average_difficulty) if state.average_difficulty else None
        correct_without_help = state.aid_statistics.get('none', {}).get('correct', 0)
        autonomy_rate = (
            correct_without_help / state.correct_total * 100.0 if state.correct_total else 0.0
        )
        evidence_status = cls.evidence_status(state)
        if evidence_status == 'insufficient':
            mastery_label = 'Evidencia insuficiente'
        elif evidence_status == 'emerging':
            mastery_label = 'Evidencia inicial'
        elif state.mastery_score < 50:
            mastery_label = 'En desarrollo'
        elif state.mastery_score < 80:
            mastery_label = 'Buen dominio'
        else:
            mastery_label = 'Dominio sólido'

        return {
            'skill_key': state.skill_key,
            'skill': state.skill_label,
            'area': state.area.nombre if state.area_id else None,
            'mastery_score': round(state.mastery_score, 1),
            'confidence_score': round(state.confidence_score, 1),
            'evidence_status': evidence_status,
            'mastery_label': mastery_label,
            'attempts_total': state.attempts_total,
            'correct_total': state.correct_total,
            'historical_precision': round(state.historical_precision, 1),
            'recent_precision': round(state.recent_precision, 1),
            'average_difficulty': difficulty_labels.get(rounded_difficulty),
            'average_response_time_ms': (
                round(state.average_response_time_ms, 1)
                if state.average_response_time_ms is not None else None
            ),
            'aid_statistics': state.aid_statistics,
            'autonomy_rate': round(autonomy_rate, 1),
            'trend': state.trend,
            'last_exposure': state.last_exposure,
            'updated_at': state.updated_at,
            'explanation': {
                'observations': state.attempts_total,
                'correct': state.correct_total,
                'historical_precision': round(state.historical_precision, 1),
                'recent_precision': round(state.recent_precision, 1),
                'average_difficulty': difficulty_labels.get(rounded_difficulty),
                'autonomous_correct': correct_without_help,
                'trend': state.trend,
                'evidence_status': evidence_status,
                'calculation': state.calculation_details,
            },
        }