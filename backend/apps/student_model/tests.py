from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from django.core.management import call_command
from io import StringIO

from apps.preguntas.models import (
    Area, OpcionRespuesta, Pregunta, PreguntaIA, ProgresoDebilidad, SubArea,
)
from apps.simulacros.models import DetalleSimulacro, Simulacro
from apps.tutor.ai_service import TutorAI
from apps.users.models import Institution, InstitutionMembership
from .models import ErrorDiagnosis, ErrorDiagnosisReviewEvent, LearningObservation, StudentSkillState
from .curricular_metadata import resolve_curricular_metadata
from .services import StudentModelService


User = get_user_model()


class StudentModelTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.student = User.objects.create_user(email='model.student@test.com', password='password123')
        self.other_student = User.objects.create_user(email='model.other@test.com', password='password123')
        self.validator = User.objects.create_user(
            email='mapping.validator@test.com', password='password123', is_staff=True, is_superuser=True,
        )
        self.client.force_authenticate(user=self.student)
        self.area = Area.objects.create(nombre='Matemáticas')
        self.subarea = SubArea.objects.create(area=self.area, nombre='Proporcionalidad')
        ProgresoDebilidad.objects.create(
            usuario=self.student, debilidad=self.subarea.nombre, area=self.area,
        )
        self.state = StudentSkillState.objects.create(
            student=self.student,
            skill_key=f'subarea:{self.subarea.id}',
            skill_label=self.subarea.nombre,
            area=self.area,
        )

    def add_observation(self, correct, difficulty='media', aid='none', activity=0, minutes_ago=0, days_ago=0):
        return LearningObservation.objects.create(
            skill_state=self.state,
            source_type='entrenamiento',
            activity_key=f'sesion:{activity}',
            is_correct=correct,
            difficulty=difficulty,
            aid_type=aid,
            response_time_ms=1200,
            observed_at=timezone.now() - timedelta(minutes=minutes_ago, days=days_ago),
        )

    def link_institution(self, user, role, name='Colegio Norte'):
        institution, _ = Institution.objects.get_or_create(name=name)
        InstitutionMembership.objects.create(institution=institution, user=user, role=role)

    def finalize_official_answer(self, question, option):
        simulacro = Simulacro.objects.create(usuario=self.student)
        DetalleSimulacro.objects.create(simulacro=simulacro, pregunta=question)
        return self.client.post(
            f'/api/simulacros/{simulacro.id}/finalizar/',
            {
                'respuestas': [{'pregunta_id': question.id, 'opcion_id': option.id}],
                'tiempo_segundos': 12,
            },
            format='json',
        )

    def create_validated_option(self, question, text, error_type, rationale):
        option = OpcionRespuesta.objects.create(
            pregunta=question,
            texto=text,
            es_correcta=False,
            diagnostic_error_type=error_type,
            diagnostic_rationale=rationale,
        )
        option.validate_diagnostic_mapping(self.validator)
        option.save()
        return option

    def create_validated_option(self, question, text, error_type, rationale):
        option = OpcionRespuesta.objects.create(
            pregunta=question,
            texto=text,
            es_correcta=False,
            diagnostic_error_type=error_type,
            diagnostic_rationale=rationale,
        )
        option.validate_diagnostic_mapping(self.validator)
        option.save()
        return option

    def refresh(self):
        return StudentModelService.refresh_state(self.state)

    def test_empty_state_has_no_artificial_mastery_or_confidence(self):
        self.refresh()
        self.assertEqual(self.state.mastery_score, 0)
        self.assertEqual(self.state.confidence_score, 0)
        self.assertEqual(self.state.trend, 'insufficient')
        self.assertEqual(StudentModelService.serialize_state(self.state)['mastery_label'], 'Evidencia insuficiente')

    def test_two_correct_answers_are_favorable_but_low_confidence(self):
        for activity in range(2):
            self.add_observation(True, activity=activity)
        self.refresh()
        self.assertGreaterEqual(self.state.mastery_score, 80)
        self.assertLess(self.state.confidence_score, 35)

    def test_single_correct_answer_has_high_performance_but_insufficient_evidence(self):
        self.add_observation(True)
        self.refresh()
        result = StudentModelService.serialize_state(self.state)
        self.assertEqual(self.state.mastery_score, 100)
        self.assertLess(self.state.confidence_score, 10)
        self.assertEqual(result['evidence_status'], 'insufficient')
        self.assertEqual(result['mastery_label'], 'Evidencia insuficiente')

    def test_equivalent_correct_rates_are_not_boosted_by_difficulty(self):
        for _ in range(4):
            self.add_observation(True, difficulty='facil')
        self.refresh()
        easy_mastery = self.state.mastery_score

        self.state.observations.all().delete()
        for _ in range(4):
            self.add_observation(True, difficulty='dificil')
        self.refresh()

        self.assertEqual(self.state.mastery_score, easy_mastery)

    def test_difficulty_diversity_increases_confidence_not_mastery(self):
        for index in range(6):
            self.add_observation(True, difficulty='media', activity=index)
        self.refresh()
        single_difficulty_confidence = self.state.confidence_score
        single_difficulty_mastery = self.state.mastery_score

        self.state.observations.all().delete()
        for index, difficulty in enumerate(['facil', 'media', 'dificil'] * 2):
            self.add_observation(True, difficulty=difficulty, activity=index)
        self.refresh()

        self.assertEqual(self.state.mastery_score, single_difficulty_mastery)
        self.assertGreater(self.state.confidence_score, single_difficulty_confidence)

    def test_many_consistent_correct_answers_raise_mastery_and_confidence(self):
        for index in range(12):
            self.add_observation(True, ['facil', 'media', 'dificil'][index % 3], activity=index // 3)
        self.refresh()
        self.assertGreaterEqual(self.state.mastery_score, 90)
        self.assertGreaterEqual(self.state.confidence_score, 60)

    def test_many_incorrect_answers_lower_mastery_while_confidence_grows(self):
        for index in range(12):
            self.add_observation(False, ['facil', 'media', 'dificil'][index % 3], activity=index // 3)
        self.refresh()
        self.assertLess(self.state.mastery_score, 10)
        self.assertGreaterEqual(self.state.confidence_score, 60)

    def test_mastery_and_confidence_scenario_matrix_for_1_2_4_10_20(self):
        confidence_by_count = []
        mastery_by_count = []
        for count in (1, 2, 4, 10, 20):
            self.state.observations.all().delete()
            for index in range(count):
                self.add_observation(True, activity=index // 4)
            self.refresh()
            confidence_by_count.append(self.state.confidence_score)
            mastery_by_count.append(self.state.mastery_score)

        self.assertEqual(mastery_by_count, sorted(mastery_by_count))
        self.assertEqual(confidence_by_count, sorted(confidence_by_count))
        self.assertEqual(mastery_by_count, [100] * 5)

    def test_mastery_orders_2_10_5_10_8_10_and_10_10(self):
        mastery_by_rate = []
        for correct_count in (2, 5, 8, 10):
            self.state.observations.all().delete()
            for index in range(10):
                self.add_observation(index < correct_count, activity=index // 3)
            self.refresh()
            mastery_by_rate.append(self.state.mastery_score)

        self.assertEqual(mastery_by_rate, sorted(mastery_by_rate))

    def test_more_help_never_improves_mastery_or_autonomy_signal(self):
        scores = []
        autonomy = []
        for aid in ('none', 'hint', 'example', 'multiple'):
            self.state.observations.all().delete()
            for index in range(10):
                self.add_observation(True, aid=aid, activity=index // 3)
            self.refresh()
            scores.append(self.state.mastery_score)
            autonomy.append(self.state.calculation_details['autonomy_quality'])

        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(autonomy, sorted(autonomy, reverse=True))

    def test_recent_outcomes_change_mastery_without_erasing_old_history(self):
        for index in range(10):
            self.add_observation(True, days_ago=180, activity=index // 3)
        for index in range(3):
            self.add_observation(False, days_ago=0, activity=4)
        self.refresh()
        recent_errors_score = self.state.mastery_score
        self.assertGreater(recent_errors_score, 0)
        self.assertLess(recent_errors_score, 50)
        self.assertEqual(self.state.trend, 'declining')

        self.state.observations.all().delete()
        for index in range(8):
            self.add_observation(False, days_ago=180, activity=index // 3)
        for index in range(4):
            self.add_observation(True, days_ago=0, activity=3)
        self.refresh()
        self.assertGreater(self.state.mastery_score, 50)
        self.assertLess(self.state.mastery_score, 100)
        self.assertEqual(self.state.trend, 'improving')

    def test_response_time_does_not_affect_mastery_or_confidence(self):
        for index in range(4):
            self.add_observation(True, activity=index)
        self.refresh()
        fast_scores = (self.state.mastery_score, self.state.confidence_score)
        self.state.observations.update(response_time_ms=120_000)
        self.refresh()
        self.assertEqual((self.state.mastery_score, self.state.confidence_score), fast_scores)
        self.assertEqual(self.state.average_response_time_ms, 120_000)

    def test_correct_difficult_items_do_not_inflate_mastery(self):
        for _ in range(4):
            self.add_observation(True, difficulty='facil')
        self.refresh()
        easy_mastery = self.state.mastery_score
        self.state.observations.all().delete()
        for _ in range(4):
            self.add_observation(True, difficulty='dificil')
        self.refresh()
        self.assertEqual(self.state.mastery_score, easy_mastery)

    def test_aid_type_and_response_time_are_preserved(self):
        self.add_observation(True, aid='none', minutes_ago=2)
        self.add_observation(True, aid='hint', minutes_ago=1)
        self.refresh()
        self.assertEqual(self.state.aid_statistics['hint'], {'attempts': 1, 'correct': 1})
        self.assertEqual(self.state.average_response_time_ms, 1200)
        self.assertEqual(StudentModelService.serialize_state(self.state)['autonomy_rate'], 50.0)

    def test_trend_detects_improving_stable_and_declining(self):
        calculate = StudentModelService.calculate_trend
        self.assertEqual(calculate([False] * 4 + [True] * 4), 'improving')
        self.assertEqual(calculate([True] * 4 + [False] * 4), 'declining')
        self.assertEqual(calculate([True] * 8), 'stable')
        self.assertEqual(calculate([False] * 8), 'stable')
        self.assertEqual(calculate([True] * 10), 'stable')
        self.assertEqual(calculate([False] * 10), 'stable')
        self.assertEqual(calculate([True, False] * 4), 'stable')
        self.assertEqual(calculate([False, True] * 4), 'stable')
        self.assertEqual(calculate([True, False] * 5), 'stable')
        self.assertEqual(calculate([False, True] * 5), 'stable')

    def test_insufficient_observations_do_not_create_trend(self):
        self.assertEqual(StudentModelService.calculate_trend([False, True, True, True, True, True, False]), 'insufficient')

    def test_evidence_status_requires_more_than_high_mastery(self):
        self.add_observation(True)
        self.refresh()
        self.assertEqual(StudentModelService.evidence_status(self.state), 'insufficient')

        for activity in range(1, 4):
            self.add_observation(True, activity=activity)
        self.refresh()
        self.assertEqual(StudentModelService.evidence_status(self.state), 'emerging')

        for activity, difficulty in enumerate(['facil', 'media', 'dificil'] * 3, start=4):
            self.add_observation(True, difficulty=difficulty, activity=activity)
        self.refresh()
        self.assertEqual(StudentModelService.evidence_status(self.state), 'supported')

    def test_student_states_are_isolated(self):
        self.add_observation(False)
        self.refresh()
        other_state = StudentSkillState.objects.create(
            student=self.other_student, skill_key=self.state.skill_key,
            skill_label=self.state.skill_label, area=self.area,
        )
        self.assertEqual(other_state.attempts_total, 0)
        self.assertEqual(other_state.mastery_score, 0)

    def test_skill_states_are_independent_for_one_student(self):
        self.add_observation(False)
        self.refresh()
        other_skill = StudentSkillState.objects.create(
            student=self.student, skill_key='area:other:tema:geometria',
            skill_label='Geometría', area=self.area,
        )
        self.assertEqual(other_skill.attempts_total, 0)
        self.assertEqual(other_skill.mastery_score, 0)

    def test_simulacro_finalization_creates_observation(self):
        question = Pregunta.objects.create(
            area=self.area, subarea=self.subarea, enunciado='Pregunta de simulacro', dificultad='dificil'
        )
        correct = OpcionRespuesta.objects.create(pregunta=question, texto='Sí', es_correcta=True)
        simulacro = Simulacro.objects.create(usuario=self.student)
        DetalleSimulacro.objects.create(simulacro=simulacro, pregunta=question)
        self.client.force_authenticate(user=self.student)
        response = self.client.post(
            f'/api/simulacros/{simulacro.id}/finalizar/',
            {'respuestas': [{'pregunta_id': question.id, 'opcion_id': correct.id}], 'tiempo_segundos': 30},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        observation = LearningObservation.objects.get(source_type='simulacro')
        self.assertEqual(observation.skill_state.skill_key, f'subarea:{self.subarea.id}')
        self.assertEqual(observation.difficulty, 'dificil')
        self.assertTrue(observation.is_correct)
        self.assertTrue(Simulacro.objects.get(id=simulacro.id).completado)

        from apps.student_model.services import StudentModelService
        StudentModelService.record_simulacro_detail(observation.detail_simulacro)
        self.assertEqual(LearningObservation.objects.filter(detail_simulacro=observation.detail_simulacro).count(), 1)

    def test_incorrect_official_answer_without_mapping_has_no_specific_diagnosis(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Unmapped distractor')
        wrong = OpcionRespuesta.objects.create(pregunta=question, texto='Incorrecta', es_correcta=False)

        response = self.finalize_official_answer(question, wrong)

        self.assertEqual(response.status_code, 200)
        observation = LearningObservation.objects.get(detail_simulacro__pregunta=question)
        self.assertFalse(observation.is_correct)
        self.assertEqual(observation.error_type, '')
        self.assertFalse(ErrorDiagnosis.objects.filter(observation=observation).exists())

    def test_correct_answer_never_creates_error_diagnosis_from_unvalidated_metadata(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Correct answer only')
        correct = OpcionRespuesta.objects.create(
            pregunta=question,
            texto='Correcta',
            es_correcta=True,
            diagnostic_error_type='conceptual',
            diagnostic_mapping_validated=False,
            diagnostic_rationale='Este mapeo deliberadamente inválido no debe aplicarse a la opción correcta.',
        )

        response = self.finalize_official_answer(question, correct)

        self.assertEqual(response.status_code, 200)
        observation = LearningObservation.objects.get(detail_simulacro__pregunta=question)
        self.assertTrue(observation.is_correct)
        self.assertFalse(ErrorDiagnosis.objects.filter(observation=observation).exists())

    def test_database_rejects_validated_mapping_without_category_and_rationale(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Invalid mapping')
        with self.assertRaises(ValidationError):
            OpcionRespuesta.objects.create(
                pregunta=question,
                texto='Unsubstantiated distractor',
                es_correcta=False,
                diagnostic_mapping_validated=True,
            )

        table = connection.ops.quote_name(OpcionRespuesta._meta.db_table)
        columns = [
            OpcionRespuesta._meta.get_field(name).column
            for name in (
                'pregunta', 'texto', 'es_correcta', 'orden', 'diagnostic_error_type',
                'diagnostic_mapping_validated', 'diagnostic_rationale',
                'diagnostic_validated_by', 'diagnostic_validated_at',
                'diagnostic_validation_digest',
            )
        ]
        quoted_columns = ', '.join(connection.ops.quote_name(column) for column in columns)
        placeholders = ', '.join(['%s'] * len(columns))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        f'INSERT INTO {table} ({quoted_columns}) VALUES ({placeholders})',
                        [
                            question.id, 'Invalid category', False, 0, 'not_a_taxonomy_value',
                            False, '', None, None, '',
                        ],
                    )

    def test_validated_mapping_category_or_rationale_change_invalidates_approval(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Mapping edits')
        option = self.create_validated_option(
            question, 'Mapped distractor', 'conceptual', 'Rationale before edit.',
        )
        original_validator_id = option.diagnostic_validated_by_id

        option.texto = 'Editing unrelated distractor wording only'
        option.save()
        option.refresh_from_db()
        self.assertTrue(option.has_validated_diagnostic_mapping)
        self.assertEqual(option.diagnostic_validated_by_id, original_validator_id)

        option.diagnostic_error_type = 'interpretation'
        option.save()
        option.refresh_from_db()
        self.assertFalse(option.diagnostic_mapping_validated)
        self.assertIsNone(option.diagnostic_validated_by_id)
        self.assertIsNone(option.diagnostic_validated_at)

        option.validate_diagnostic_mapping(self.validator)
        option.save()
        option.refresh_from_db()
        self.assertTrue(option.has_validated_diagnostic_mapping)
        self.assertEqual(option.diagnostic_validated_by, self.validator)
        self.assertIsNotNone(option.diagnostic_validated_at)

        option.diagnostic_rationale = 'A new rationale requires renewed approval.'
        option.save()
        option.refresh_from_db()
        self.assertFalse(option.diagnostic_mapping_validated)

    def test_mapping_validation_requires_an_authenticated_staff_reviewer(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Validator identity')
        blank_rationale = OpcionRespuesta.objects.create(
            pregunta=question,
            texto='Blank rationale distractor',
            es_correcta=False,
            diagnostic_error_type='conceptual',
            diagnostic_rationale='   \t ',
        )
        with self.assertRaises(ValidationError):
            blank_rationale.validate_diagnostic_mapping(self.validator)

        option = OpcionRespuesta.objects.create(
            pregunta=question,
            texto='Candidate distractor',
            es_correcta=False,
            diagnostic_error_type='conceptual',
            diagnostic_rationale='A rationale ready for explicit validation.',
        )
        with self.assertRaises(ValidationError):
            option.validate_diagnostic_mapping(self.student)

        option.validate_diagnostic_mapping(self.validator)
        option.save()
        option.refresh_from_db()
        self.assertTrue(option.diagnostic_mapping_validated)
        self.assertEqual(option.diagnostic_validated_by, self.validator)
        self.assertIsNotNone(option.diagnostic_validated_at)

    def test_bulk_orm_mapping_edit_invalidates_validation_and_raw_edit_digest_is_rejected(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Bulk mapping edit')
        option = self.create_validated_option(
            question, 'Mapped distractor', 'conceptual', 'Validated explanation.',
        )

        OpcionRespuesta.objects.filter(pk=option.pk).update(diagnostic_rationale='Changed through queryset update.')
        option.refresh_from_db()
        self.assertFalse(option.diagnostic_mapping_validated)
        self.assertFalse(option.has_validated_diagnostic_mapping)

        self.create_validated_option(
            question, 'Second mapped distractor', 'interpretation', 'Second approved rationale.',
        )
        second = OpcionRespuesta.objects.get(texto='Second mapped distractor')
        table = connection.ops.quote_name(OpcionRespuesta._meta.db_table)
        rationale_column = connection.ops.quote_name(OpcionRespuesta._meta.get_field('diagnostic_rationale').column)
        id_column = connection.ops.quote_name(OpcionRespuesta._meta.pk.column)
        with connection.cursor() as cursor:
            cursor.execute(
                f'UPDATE {table} SET {rationale_column} = %s WHERE {id_column} = %s',
                ['Changed outside model save.', second.pk],
            )
        second.refresh_from_db()
        self.assertTrue(second.diagnostic_mapping_validated)
        self.assertFalse(second.has_validated_diagnostic_mapping)

    def test_invalid_diagnostic_category_is_rejected_by_model_and_database(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Invalid category')
        with self.assertRaises(ValidationError):
            OpcionRespuesta.objects.create(
                pregunta=question,
                texto='Bad category',
                es_correcta=False,
                diagnostic_error_type='procedural_unknown',
            )

        table = connection.ops.quote_name(OpcionRespuesta._meta.db_table)
        columns = [
            OpcionRespuesta._meta.get_field(name).column
            for name in ('pregunta', 'texto', 'es_correcta', 'orden', 'diagnostic_error_type')
        ]
        quoted_columns = ', '.join(connection.ops.quote_name(column) for column in columns)
        placeholders = ', '.join(['%s'] * len(columns))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    columns = [
                        OpcionRespuesta._meta.get_field(name).column
                        for name in (
                            'pregunta', 'texto', 'es_correcta', 'orden', 'diagnostic_error_type',
                            'diagnostic_mapping_validated', 'diagnostic_rationale',
                            'diagnostic_validated_by', 'diagnostic_validated_at',
                            'diagnostic_validation_digest',
                        )
                    ]
                    quoted_columns = ', '.join(connection.ops.quote_name(column) for column in columns)
                    placeholders = ', '.join(['%s'] * len(columns))
                    cursor.execute(
                        f'INSERT INTO {table} ({quoted_columns}) VALUES ({placeholders})',
                        [
                            question.id, 'Bad raw category', False, 0, 'procedural_unknown',
                            False, '', None, None, '',
                        ],
                    )

    def test_diagnosis_service_rejects_category_outside_allowed_taxonomy(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Taxonomy guard')
        wrong = self.create_validated_option(
            question, 'Mapped answer', 'interpretation', 'Validated mapping rationale.',
        )
        with patch(
            'apps.student_model.services.ERROR_DIAGNOSIS_CHOICES',
            [('conceptual', 'Conceptual')],
        ):
            self.finalize_official_answer(question, wrong)

        observation = LearningObservation.objects.get(detail_simulacro__pregunta=question)
        self.assertFalse(ErrorDiagnosis.objects.filter(observation=observation).exists())
        self.assertEqual(observation.diagnosis_processing_status, 'failed')
        self.assertIn('taxonomía', observation.diagnosis_last_error)

    def test_validated_distractor_mapping_creates_pending_idempotent_hypothesis(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Mapped distractor')
        wrong = self.create_validated_option(
            question,
            'Distractor de interpretación',
            'interpretation',
            'Este distractor intercambia los datos explícitos del enunciado.',
        )

        response = self.finalize_official_answer(question, wrong)

        self.assertEqual(response.status_code, 200)
        observation = LearningObservation.objects.get(detail_simulacro__pregunta=question)
        diagnosis = ErrorDiagnosis.objects.get(observation=observation)
        self.assertEqual(diagnosis.error_type, 'interpretation')
        self.assertEqual(diagnosis.status, 'pending')
        self.assertEqual(diagnosis.source, 'validated_option_mapping')
        self.assertEqual(diagnosis.source_option, wrong)
        self.assertEqual(diagnosis.justification, wrong.diagnostic_rationale)

        wrong.diagnostic_error_type = 'conceptual'
        wrong.save()
        diagnosis.refresh_from_db()
        self.assertEqual(diagnosis.error_type, 'interpretation')
        self.assertEqual(diagnosis.justification, 'Este distractor intercambia los datos explícitos del enunciado.')

        mastery_before_retry = observation.skill_state.mastery_score
        StudentModelService.record_simulacro_detail(observation.detail_simulacro)
        observation.refresh_from_db()
        self.assertEqual(ErrorDiagnosis.objects.filter(observation=observation).count(), 1)
        self.assertEqual(observation.skill_state.mastery_score, mastery_before_retry)

    def test_invalid_unvalidated_mapping_does_not_create_hypothesis(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Unvalidated mapping')
        wrong = OpcionRespuesta.objects.create(
            pregunta=question,
            texto='Possible distractor',
            es_correcta=False,
            diagnostic_error_type='conceptual',
            diagnostic_mapping_validated=False,
            diagnostic_rationale='Solo una explicación no confirma la asociación.',
        )

        self.finalize_official_answer(question, wrong)

        observation = LearningObservation.objects.get(detail_simulacro__pregunta=question)
        self.assertFalse(ErrorDiagnosis.objects.filter(observation=observation).exists())

    def test_diagnostic_failure_does_not_rollback_observation_or_activity(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Recoverable diagnosis')
        wrong = self.create_validated_option(
            question,
            'Mapped but diagnosis service fails',
            'procedure_calculation',
            'Rationale prepared for the mapped distractor.',
        )
        with patch.object(
            StudentModelService,
            'process_diagnosis_for_observation',
            side_effect=RuntimeError('diagnosis storage unavailable'),
        ):
            response = self.finalize_official_answer(question, wrong)

        self.assertEqual(response.status_code, 200)
        observation = LearningObservation.objects.get(detail_simulacro__pregunta=question)
        self.assertFalse(observation.is_correct)
        self.assertFalse(ErrorDiagnosis.objects.filter(observation=observation).exists())
        self.assertEqual(observation.diagnosis_processing_status, 'failed')

    def test_service_rejects_option_belonging_to_a_different_question(self):
        question_a = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Response question')
        question_b = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Option question')
        mapped_option = self.create_validated_option(
            question_b, 'Wrong-question option', 'conceptual', 'Validated only for question B.',
        )
        simulacro = Simulacro.objects.create(usuario=self.student)
        detail = DetalleSimulacro.objects.create(
            simulacro=simulacro,
            pregunta=question_b,
            opcion_seleccionada=mapped_option,
            es_correcta=False,
        )
        observation = LearningObservation.objects.create(
            skill_state=self.state,
            source_type='simulacro',
            detail_simulacro=detail,
            activity_key=f'simulacro:{simulacro.id}',
            question=question_a,
            is_correct=False,
            difficulty='media',
            aid_type='none',
            observed_at=timezone.now(),
        )

        StudentModelService.process_diagnosis_for_observation(observation)

        self.assertFalse(ErrorDiagnosis.objects.filter(observation=observation).exists())
        observation.refresh_from_db()
        self.assertEqual(observation.diagnosis_processing_status, 'failed')
        self.assertIn('no coincide', observation.diagnosis_last_error)

    def test_ai_error_label_does_not_become_structured_diagnosis(self):
        tutor_question = {
            'enunciado': 'AI question with an unverified error label',
            'dificultad': 'media',
            'pista': 'Pista',
            'ejemplo': 'Ejemplo',
            'explicacion': 'Explicación',
            'opciones': [
                {'texto': 'Correcta', 'es_correcta': True},
                {'texto': 'Incorrecta A', 'es_correcta': False},
                {'texto': 'Incorrecta B', 'es_correcta': False},
                {'texto': 'Incorrecta C', 'es_correcta': False},
            ],
        }
        with patch('apps.tutor.views.TutorAI.get_instance') as get_instance:
            tutor = get_instance.return_value
            tutor.generar_pregunta_entrenamiento.return_value = tutor_question
            tutor.validar_pregunta_entrenamiento.side_effect = TutorAI.validar_pregunta_entrenamiento
            tutor.diagnosticar_error.return_value = {'tipo_error': 'conceptual'}

            start = self.client.post(
                '/api/tutor/entrenamiento/iniciar/',
                {'debilidad': self.subarea.nombre},
                format='json',
            )
            question = PreguntaIA.objects.get(id=start.data['id'])
            wrong = question.opciones.filter(es_correcta=False).first()
            answer = self.client.post(
                '/api/tutor/entrenamiento/responder/',
                {
                    'pregunta_ia_id': question.id,
                    'opcion_id': wrong.id,
                    'sesion_id': start.data['sesion_id'],
                },
                format='json',
            )

        self.assertEqual(answer.status_code, 200)
        observation = LearningObservation.objects.get(training_attempt__pregunta_ia=question)
        self.assertFalse(observation.is_correct)
        self.assertEqual(observation.error_type, '')
        self.assertFalse(ErrorDiagnosis.objects.filter(observation=observation).exists())
        tutor.diagnosticar_error.assert_not_called()
        self.assertIsNone(ProgresoDebilidad.objects.get(usuario=self.student).historial_recuperacion[-1]['tipo_error'])

    def test_offline_retry_keeps_one_mapped_diagnosis(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Offline mapped distractor', eligibility_status='eligible')
        correct = OpcionRespuesta.objects.create(pregunta=question, texto='Correcta', es_correcta=True)
        wrong = self.create_validated_option(
            question,
            'Distractor validado',
            'concept_confusion',
            'El distractor aplica un concepto alternativo explícitamente identificado.',
        )
        payload = {
            'client_simulation_id': str(uuid4()),
            'puntaje': 0,
            'detalles': [{
                'pregunta': {
                    'enunciado': question.enunciado,
                    'opciones': [
                        {'id': correct.id, 'texto': correct.texto},
                        {'id': wrong.id, 'texto': wrong.texto},
                    ],
                },
                'opcion_seleccionada': wrong.id,
                'es_correcta': True,
            }],
        }

        first = self.client.post('/api/simulacros/sincronizar_offline/', payload, format='json')
        retry = self.client.post('/api/simulacros/sincronizar_offline/', payload, format='json')

        self.assertEqual(first.status_code, 201)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(ErrorDiagnosis.objects.count(), 1)
        diagnosis = ErrorDiagnosis.objects.get()
        self.assertEqual(diagnosis.status, 'pending')
        self.assertEqual(diagnosis.error_type, 'concept_confusion')

    def test_offline_failed_hypothesis_recovers_without_recounting_response(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Recover offline diagnosis', eligibility_status='eligible')
        correct = OpcionRespuesta.objects.create(pregunta=question, texto='Correcta', es_correcta=True)
        wrong = self.create_validated_option(
            question, 'Mapped wrong option', 'procedure_calculation',
            'La opción refleja un procedimiento alternativo validado.',
        )
        payload = {
            'client_simulation_id': str(uuid4()),
            'puntaje': 0,
            'detalles': [{
                'pregunta': {
                    'enunciado': question.enunciado,
                    'opciones': [
                        {'id': correct.id, 'texto': correct.texto},
                        {'id': wrong.id, 'texto': wrong.texto},
                    ],
                },
                'opcion_seleccionada': wrong.id,
                'es_correcta': True,
            }],
        }

        with patch(
            'apps.student_model.services.ErrorDiagnosis.objects.get_or_create',
            side_effect=DatabaseError('temporary diagnosis database failure'),
        ):
            first = self.client.post('/api/simulacros/sincronizar_offline/', payload, format='json')

        self.assertEqual(first.status_code, 201)
        observation = LearningObservation.objects.get(source_type='simulacro')
        self.assertFalse(observation.is_correct)
        self.assertEqual(observation.diagnosis_processing_status, 'failed')
        self.assertEqual(observation.diagnosis_processing_attempts, 1)
        mastery_after_answer = observation.skill_state.mastery_score
        self.assertEqual(DetalleSimulacro.objects.filter(simulacro_id=first.data['id']).count(), 1)

        output = StringIO()
        call_command('recover_error_diagnoses', limit=10, max_attempts=5, stdout=output)
        observation.refresh_from_db()
        self.assertEqual(observation.diagnosis_processing_status, 'completed')
        self.assertEqual(observation.diagnosis_processing_attempts, 2)
        self.assertEqual(ErrorDiagnosis.objects.filter(observation=observation).count(), 1)
        self.assertEqual(DetalleSimulacro.objects.filter(simulacro_id=first.data['id']).count(), 1)
        observation.skill_state.refresh_from_db()
        self.assertEqual(observation.skill_state.mastery_score, mastery_after_answer)

        call_command('recover_error_diagnoses', limit=10, max_attempts=5, stdout=StringIO())
        self.assertEqual(ErrorDiagnosis.objects.filter(observation=observation).count(), 1)
        self.assertEqual(LearningObservation.objects.filter(source_type='simulacro').count(), 1)

    def test_student_diagnosis_list_is_private_and_students_cannot_review(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Private diagnosis')
        wrong = self.create_validated_option(
            question, 'Mapped option', 'attention',
            'Validación explícita limitada a este distractor.',
        )
        self.finalize_official_answer(question, wrong)
        diagnosis = ErrorDiagnosis.objects.get()

        self.client.force_authenticate(user=self.student)
        own_list = self.client.get('/api/estadisticas/student-model/diagnoses/')
        denied_review = self.client.patch(
            f'/api/estadisticas/student-model/diagnoses/{diagnosis.id}/review/',
            {'status': 'confirmed', 'review_note': 'No permitido al estudiante.'},
            format='json',
        )

        self.assertEqual(own_list.status_code, 200)
        self.assertEqual([item['id'] for item in own_list.data], [diagnosis.id])
        self.assertIn('Posible', own_list.data[0]['student_message'])
        self.assertEqual(denied_review.status_code, 404)
        diagnosis.refresh_from_db()
        self.assertEqual(diagnosis.status, 'pending')

        self.client.force_authenticate(user=self.other_student)
        other_list = self.client.get('/api/estadisticas/student-model/diagnoses/')
        self.assertEqual(other_list.status_code, 200)
        self.assertEqual(other_list.data, [])

    def test_same_school_teacher_can_review_and_other_school_teacher_cannot(self):
        self.student.school = 'Colegio Norte'
        self.student.save(update_fields=['school'])
        self.link_institution(self.student, 'student')
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Teacher reviewed diagnosis')
        wrong = self.create_validated_option(
            question, 'Mapped option', 'interpretation',
            'El distractor contradice una relación explícita del texto.',
        )
        self.finalize_official_answer(question, wrong)
        diagnosis = ErrorDiagnosis.objects.get()
        state = diagnosis.observation.skill_state
        mastery_before = state.mastery_score

        teacher = User.objects.create_user(
            email='review.teacher@test.com', password='password123', is_teacher=True,
            school=' colegio norte ',
        )
        self.link_institution(teacher, 'teacher')
        outsider = User.objects.create_user(
            email='outsider.teacher@test.com', password='password123', is_teacher=True,
            school='Colegio Sur',
        )
        self.client.force_authenticate(user=outsider)
        denied = self.client.patch(
            f'/api/estadisticas/student-model/diagnoses/{diagnosis.id}/review/',
            {'status': 'refuted', 'review_note': 'No pertenece a mi colegio.'},
            format='json',
        )
        self.assertEqual(denied.status_code, 404)

        self.client.force_authenticate(user=teacher)
        teacher_list = self.client.get('/api/estadisticas/student-model/diagnoses/')
        self.assertEqual(teacher_list.status_code, 200)
        self.assertEqual([item['id'] for item in teacher_list.data], [diagnosis.id])
        self.assertEqual(teacher_list.data[0]['student_id'], self.student.id)
        missing_note = self.client.patch(
            f'/api/estadisticas/student-model/diagnoses/{diagnosis.id}/review/',
            {'status': 'confirmed'},
            format='json',
        )
        whitespace_note = self.client.patch(
            f'/api/estadisticas/student-model/diagnoses/{diagnosis.id}/review/',
            {'status': 'confirmed', 'review_note': '   \t  '},
            format='json',
        )
        confirmed = self.client.patch(
            f'/api/estadisticas/student-model/diagnoses/{diagnosis.id}/review/',
            {'status': 'confirmed', 'review_note': 'La revisión docente verificó el distractor en el enunciado.'},
            format='json',
        )

        self.assertEqual(missing_note.status_code, 400)
        self.assertEqual(whitespace_note.status_code, 400)
        self.assertEqual(confirmed.status_code, 200)
        stale_status = diagnosis.status
        stale_updated_at = diagnosis.updated_at
        diagnosis.refresh_from_db()
        state.refresh_from_db()
        self.assertEqual(diagnosis.status, 'confirmed')
        self.assertEqual(diagnosis.reviewed_by, teacher)
        self.assertEqual(state.mastery_score, mastery_before)
        event = ErrorDiagnosisReviewEvent.objects.get(diagnosis=diagnosis)
        self.assertEqual((event.previous_status, event.new_status), ('pending', 'confirmed'))
        self.assertEqual(event.reviewer, teacher)
        self.assertEqual(event.justification, diagnosis.review_note)
        self.assertIsNotNone(event.reviewed_at)

        stale_update_count = ErrorDiagnosis.objects.filter(
            pk=diagnosis.pk,
            status=stale_status,
            updated_at=stale_updated_at,
        ).update(status='refuted')
        self.assertEqual(stale_update_count, 0)

        with self.assertRaises(ValidationError):
            event.justification = 'Edited history'
            event.save()
        with self.assertRaises(ValidationError):
            event.delete()

        corrected = self.client.patch(
            f'/api/estadisticas/student-model/diagnoses/{diagnosis.id}/review/',
            {'status': 'refuted', 'review_note': 'La segunda revisión refutó la interpretación inicial.'},
            format='json',
        )
        repeated = self.client.patch(
            f'/api/estadisticas/student-model/diagnoses/{diagnosis.id}/review/',
            {'status': 'refuted', 'review_note': 'La segunda revisión refutó la interpretación inicial.'},
            format='json',
        )
        diagnosis.refresh_from_db()
        self.assertEqual(corrected.status_code, 200)
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(diagnosis.status, 'refuted')
        events = list(ErrorDiagnosisReviewEvent.objects.filter(diagnosis=diagnosis))
        self.assertEqual(
            [(item.previous_status, item.new_status) for item in events],
            [('pending', 'confirmed'), ('confirmed', 'refuted')],
        )

    def test_teacher_cannot_refute_a_diagnosis_from_another_school(self):
        self.student.school = 'Colegio Norte'
        self.student.save(update_fields=['school'])
        self.link_institution(self.student, 'student')
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Refuted diagnosis')
        wrong = self.create_validated_option(
            question, 'Mapped option', 'attention',
            'La opción se asocia a una señal específica validada.',
        )
        self.finalize_official_answer(question, wrong)
        diagnosis = ErrorDiagnosis.objects.get()
        teacher = User.objects.create_user(
            email='refute.teacher@test.com', password='password123', is_teacher=True,
            school='Colegio Norte',
        )
        self.link_institution(teacher, 'teacher')
        self.client.force_authenticate(user=teacher)

        response = self.client.patch(
            f'/api/estadisticas/student-model/diagnoses/{diagnosis.id}/review/',
            {'status': 'refuted', 'review_note': 'La revisión no encontró evidencia suficiente.'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        diagnosis.refresh_from_db()
        self.assertEqual(diagnosis.status, 'refuted')

    def test_review_compare_and_swap_loser_returns_conflict_without_event(self):
        self.student.school = 'Colegio Norte'
        self.student.save(update_fields=['school'])
        self.link_institution(self.student, 'student')
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Review race')
        option = self.create_validated_option(
            question, 'Mapped option', 'conceptual', 'Rationale used for review race test.',
        )
        self.finalize_official_answer(question, option)
        diagnosis = ErrorDiagnosis.objects.get()
        teacher = User.objects.create_user(
            email='race.teacher@test.com', password='password123', is_teacher=True,
            school='Colegio Norte',
        )
        self.link_institution(teacher, 'teacher')
        self.client.force_authenticate(user=teacher)

        with patch('django.db.models.query.QuerySet.update', return_value=0):
            response = self.client.patch(
                f'/api/estadisticas/student-model/diagnoses/{diagnosis.id}/review/',
                {'status': 'confirmed', 'review_note': 'Another reviewer won the compare-and-swap.'},
                format='json',
            )

        self.assertEqual(response.status_code, 409)
        diagnosis.refresh_from_db()
        self.assertEqual(diagnosis.status, 'pending')
        self.assertFalse(ErrorDiagnosisReviewEvent.objects.filter(diagnosis=diagnosis).exists())

    @patch('apps.tutor.views.TutorAI.get_instance')
    def test_training_attempt_creates_observation_with_aid_and_time(self, get_instance):
        tutor = get_instance.return_value
        tutor.generar_pregunta_entrenamiento.return_value = {
            'enunciado': 'Pregunta de entrenamiento', 'dificultad': 'media',
            'pista': 'Pista', 'ejemplo': 'Ejemplo', 'explicacion': 'Explicación',
            'opciones': [
                {'texto': 'Correcta', 'es_correcta': True},
                {'texto': 'No', 'es_correcta': False},
                {'texto': 'Tampoco', 'es_correcta': False},
                {'texto': 'Otra', 'es_correcta': False},
            ],
        }
        tutor.validar_pregunta_entrenamiento.side_effect = TutorAI.validar_pregunta_entrenamiento
        start = self.client.post('/api/tutor/entrenamiento/iniciar/', {'debilidad': self.subarea.nombre}, format='json')
        question = PreguntaIA.objects.get(id=start.data['id'])
        answer = question.opciones.get(es_correcta=True)
        response = self.client.post(
            '/api/tutor/entrenamiento/responder/',
            {
                'pregunta_ia_id': question.id, 'opcion_id': answer.id,
                'sesion_id': start.data['sesion_id'], 'pista_utilizada': True,
                'tiempo_respuesta_ms': 2450,
            }, format='json',
        )
        self.assertEqual(response.status_code, 200)
        observation = LearningObservation.objects.get(source_type='entrenamiento')
        self.assertEqual(observation.aid_type, 'hint')
        self.assertEqual(observation.response_time_ms, 2450)
        self.assertEqual(observation.training_attempt.numero_intento, 1)

        from apps.student_model.services import StudentModelService
        StudentModelService.record_training_attempt(observation.training_attempt)
        self.assertEqual(LearningObservation.objects.filter(training_attempt=observation.training_attempt).count(), 1)

    @patch('apps.student_model.services.StudentModelService.record_training_attempt', side_effect=RuntimeError('projection unavailable'))
    @patch('apps.tutor.views.TutorAI.get_instance')
    def test_student_model_failure_does_not_break_training_or_legacy_progress(self, get_instance, record_observation):
        tutor = get_instance.return_value
        tutor.generar_pregunta_entrenamiento.return_value = {
            'enunciado': 'Resilient training question', 'dificultad': 'media',
            'pista': 'Hint', 'ejemplo': 'Example', 'explicacion': 'Explanation',
            'opciones': [
                {'texto': 'Correct', 'es_correcta': True},
                {'texto': 'Wrong 1', 'es_correcta': False},
                {'texto': 'Wrong 2', 'es_correcta': False},
                {'texto': 'Wrong 3', 'es_correcta': False},
            ],
        }
        tutor.validar_pregunta_entrenamiento.side_effect = TutorAI.validar_pregunta_entrenamiento
        start = self.client.post('/api/tutor/entrenamiento/iniciar/', {'debilidad': self.subarea.nombre}, format='json')
        question = PreguntaIA.objects.get(id=start.data['id'])
        answer = question.opciones.get(es_correcta=True)

        response = self.client.post(
            '/api/tutor/entrenamiento/responder/',
            {'pregunta_ia_id': question.id, 'opcion_id': answer.id, 'sesion_id': start.data['sesion_id']},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(ProgresoDebilidad.objects.get(usuario=self.student).intentos_totales, 1)
        record_observation.assert_called_once()

    def test_offline_sync_first_and_repeated_posts_are_idempotent(self):
        question = Pregunta.objects.create(
            area=self.area, subarea=self.subarea, enunciado='Offline question', eligibility_status='eligible',
        )
        correct = OpcionRespuesta.objects.create(pregunta=question, texto='Correcta', es_correcta=True)
        wrong = OpcionRespuesta.objects.create(pregunta=question, texto='Incorrecta', es_correcta=False)
        payload = {
            'client_simulation_id': str(uuid4()),
            'puntaje': 100,
            'tiempo_usado_segundos': 25,
            'detalles': [{
                'pregunta': {
                    'enunciado': question.enunciado,
                    'opciones': [
                        {'id': correct.id, 'texto': correct.texto},
                        {'id': wrong.id, 'texto': wrong.texto},
                    ],
                },
                'opcion_seleccionada': correct.id,
                'es_correcta': True,
            }],
        }

        first = self.client.post('/api/simulacros/sincronizar_offline/', payload, format='json')
        second = self.client.post('/api/simulacros/sincronizar_offline/', payload, format='json')
        third = self.client.post('/api/simulacros/sincronizar_offline/', payload, format='json')

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(third.status_code, 200)
        self.assertEqual(first.data['id'], second.data['id'])
        self.assertEqual(first.data['id'], third.data['id'])
        self.assertEqual(Simulacro.objects.filter(usuario=self.student).count(), 1)
        self.assertEqual(DetalleSimulacro.objects.filter(simulacro__usuario=self.student).count(), 1)
        self.assertEqual(LearningObservation.objects.filter(source_type='simulacro').count(), 1)

    def test_two_client_ids_create_distinct_simulations_for_same_user(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Repeatable question', eligibility_status='eligible')
        correct = OpcionRespuesta.objects.create(pregunta=question, texto='Correcta', es_correcta=True)
        payload = {
            'puntaje': 100,
            'detalles': [{
                'pregunta': {'enunciado': question.enunciado, 'opciones': [{'id': correct.id, 'texto': correct.texto}]},
                'opcion_seleccionada': correct.id,
            }],
        }
        first = self.client.post('/api/simulacros/sincronizar_offline/', {**payload, 'client_simulation_id': str(uuid4())}, format='json')
        second = self.client.post('/api/simulacros/sincronizar_offline/', {**payload, 'client_simulation_id': str(uuid4())}, format='json')

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertNotEqual(first.data['id'], second.data['id'])
        self.assertEqual(Simulacro.objects.filter(usuario=self.student).count(), 2)
        self.assertEqual(LearningObservation.objects.filter(source_type='simulacro').count(), 2)

    def test_same_client_id_is_scoped_to_user(self):
        client_id = str(uuid4())
        payload = {'client_simulation_id': client_id, 'puntaje': 0, 'detalles': []}
        first = self.client.post('/api/simulacros/sincronizar_offline/', payload, format='json')
        self.client.force_authenticate(user=self.other_student)
        second = self.client.post('/api/simulacros/sincronizar_offline/', payload, format='json')

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertNotEqual(first.data['id'], second.data['id'])
        self.assertEqual(Simulacro.objects.filter(client_simulation_id=client_id).count(), 2)

    def test_offline_simulation_with_multiple_questions_does_not_duplicate_details(self):
        questions = [
            Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado=f'Offline multi {index}', eligibility_status='eligible')
            for index in range(3)
        ]
        details = []
        for index, question in enumerate(questions):
            option = OpcionRespuesta.objects.create(pregunta=question, texto=f'Answer {index}', es_correcta=True)
            details.append({
                'pregunta': {'enunciado': question.enunciado, 'opciones': [{'id': option.id, 'texto': option.texto}]},
                'opcion_seleccionada': option.id,
            })
        payload = {'client_simulation_id': str(uuid4()), 'puntaje': 100, 'detalles': details}

        self.client.post('/api/simulacros/sincronizar_offline/', payload, format='json')
        self.client.post('/api/simulacros/sincronizar_offline/', payload, format='json')

        self.assertEqual(DetalleSimulacro.objects.filter(simulacro__usuario=self.student).count(), 3)
        self.assertEqual(LearningObservation.objects.filter(source_type='simulacro').count(), 3)

    def test_offline_retry_repairs_missing_observation_without_duplicating_detail(self):
        question = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Recover observation', eligibility_status='eligible')
        option = OpcionRespuesta.objects.create(pregunta=question, texto='Correcta', es_correcta=True)
        payload = {
            'client_simulation_id': str(uuid4()),
            'puntaje': 100,
            'detalles': [{
                'pregunta': {'enunciado': question.enunciado, 'opciones': [{'id': option.id, 'texto': option.texto}]},
                'opcion_seleccionada': option.id,
            }],
        }
        initial = self.client.post('/api/simulacros/sincronizar_offline/', payload, format='json')
        detail = DetalleSimulacro.objects.get(simulacro_id=initial.data['id'])
        LearningObservation.objects.filter(detail_simulacro=detail).delete()

        retry = self.client.post('/api/simulacros/sincronizar_offline/', payload, format='json')

        self.assertEqual(retry.status_code, 200)
        self.assertEqual(DetalleSimulacro.objects.filter(simulacro_id=initial.data['id']).count(), 1)
        self.assertEqual(LearningObservation.objects.filter(detail_simulacro=detail).count(), 1)

    def test_offline_sync_requires_client_simulation_id(self):
        response = self.client.post('/api/simulacros/sincronizar_offline/', {'detalles': []}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_offline_sync_uses_official_correctness_not_client_result(self):
        question = Pregunta.objects.create(
            area=self.area, subarea=self.subarea, enunciado='Offline integrity question', eligibility_status='eligible',
        )
        correct = OpcionRespuesta.objects.create(pregunta=question, texto='Correcta', es_correcta=True)
        wrong = OpcionRespuesta.objects.create(pregunta=question, texto='Incorrecta', es_correcta=False)
        response = self.client.post(
            '/api/simulacros/sincronizar_offline/',
            {
                'client_simulation_id': str(uuid4()),
                'puntaje': 100,
                'detalles': [{
                    'pregunta': {
                        'enunciado': question.enunciado,
                        'opciones': [
                            {'id': correct.id, 'texto': correct.texto},
                            {'id': wrong.id, 'texto': wrong.texto},
                        ],
                    },
                    'opcion_seleccionada': wrong.id,
                    'es_correcta': True,
                }],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 201)
        observation = LearningObservation.objects.get(source_type='simulacro')
        self.assertFalse(observation.is_correct)
        self.assertEqual(Simulacro.objects.get(id=response.data['id']).puntaje_total, 0)

    def test_progress_debilidad_remains_operational(self):
        progress = ProgresoDebilidad.objects.get(
            usuario=self.student, debilidad=self.subarea.nombre,
        )
        progress.registrar_intento(True, dificultad='media')
        progress.refresh_from_db()
        self.assertEqual(progress.intentos_totales, 1)
        self.assertEqual(progress.aciertos_totales, 1)
        self.assertEqual(StudentSkillState.objects.filter(student=self.student).count(), 1)

    def test_student_model_endpoints_only_expose_own_states(self):
        self.add_observation(True)
        self.refresh()
        other_state = StudentSkillState.objects.create(
            student=self.other_student, skill_key='area:other:tema:privada',
            skill_label='Privada', area=self.area,
        )
        self.client.force_authenticate(user=self.student)
        summary = self.client.get('/api/estadisticas/student-model/')
        own_detail = self.client.get(f'/api/estadisticas/student-model/{self.state.skill_key}/')
        detail = self.client.get(f'/api/estadisticas/student-model/{other_state.skill_key}/')
        self.assertEqual(summary.status_code, 200)
        self.assertEqual([item['skill_key'] for item in summary.data], [self.state.skill_key])
        self.assertEqual(own_detail.status_code, 200)
        self.assertIn('calculation', own_detail.data['explanation'])
        self.assertEqual(detail.status_code, 404)

        teacher = User.objects.create_user(
            email='model.teacher@test.com', password='password123', is_teacher=True,
        )
        self.client.force_authenticate(user=teacher)
        teacher_read = self.client.get(f'/api/estadisticas/student-model/{self.state.skill_key}/')
        self.assertEqual(teacher_read.status_code, 404)

    def create_private_diagnosis(self):
        question = Pregunta.objects.create(
            area=self.area, subarea=self.subarea, enunciado='Diagnóstico privado de prueba',
        )
        wrong = self.create_validated_option(
            question, 'Opción mapeada', 'attention',
            'Validación explícita limitada a este distractor.',
        )
        self.client.force_authenticate(user=self.student)
        self.finalize_official_answer(question, wrong)
        return ErrorDiagnosis.objects.get()

    def test_superuser_without_explicit_grant_cannot_read_or_review_private_diagnoses(self):
        diagnosis = self.create_private_diagnosis()
        superuser = User.objects.create_user(
            email='model.superuser@test.com', password='password123', is_superuser=True, is_staff=True,
        )
        self.client.force_authenticate(user=superuser)
        listing = self.client.get('/api/estadisticas/student-model/diagnoses/')
        review = self.client.patch(
            f'/api/estadisticas/student-model/diagnoses/{diagnosis.id}/review/',
            {'status': 'confirmed', 'review_note': 'Intento de superusuario.'},
            format='json',
        )

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data, [])
        self.assertNotIn('Diagnóstico privado de prueba', str(listing.data))
        self.assertEqual(review.status_code, 404)
        diagnosis.refresh_from_db()
        self.assertEqual(diagnosis.status, 'pending')
        self.assertFalse(diagnosis.review_events.exists())

    def test_teacher_without_membership_is_denied_private_diagnoses(self):
        diagnosis = self.create_private_diagnosis()
        teacher = User.objects.create_user(
            email='model.nomember@test.com', password='password123', is_teacher=True, school='Colegio Norte',
        )
        self.client.force_authenticate(user=teacher)
        listing = self.client.get('/api/estadisticas/student-model/diagnoses/')
        review = self.client.patch(
            f'/api/estadisticas/student-model/diagnoses/{diagnosis.id}/review/',
            {'status': 'confirmed', 'review_note': 'Sin membresía.'},
            format='json',
        )

        self.assertEqual(listing.status_code, 403)
        self.assertNotIn('Diagnóstico privado de prueba', str(listing.data))
        self.assertNotIn('student_id', str(listing.data))
        self.assertEqual(review.status_code, 404)
        diagnosis.refresh_from_db()
        self.assertEqual(diagnosis.status, 'pending')

    def test_other_student_cannot_read_or_review_diagnosis_of_student(self):
        diagnosis = self.create_private_diagnosis()
        self.client.force_authenticate(user=self.other_student)
        listing = self.client.get('/api/estadisticas/student-model/diagnoses/')
        review = self.client.patch(
            f'/api/estadisticas/student-model/diagnoses/{diagnosis.id}/review/',
            {'status': 'confirmed', 'review_note': 'Otro estudiante.'},
            format='json',
        )

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data, [])
        self.assertEqual(review.status_code, 404)
        diagnosis.refresh_from_db()
        self.assertEqual(diagnosis.status, 'pending')

    def test_student_model_endpoints_require_authentication(self):
        self.client.force_authenticate(user=None)
        response = self.client.get('/api/estadisticas/student-model/')
        self.assertEqual(response.status_code, 401)

    def create_failed_official_detail(
        self,
        *,
        user=None,
        area=None,
        subarea=None,
        competence='interpretar',
        enunciado='Pregunta oficial de origen',
    ):
        user = user or self.student
        area = area or self.area
        question = Pregunta.objects.create(
            area=area,
            subarea=subarea,
            enunciado=enunciado,
            competencia=competence,
        )
        option = OpcionRespuesta.objects.create(
            pregunta=question,
            texto='Opción seleccionada',
            es_correcta=False,
        )
        simulacro = Simulacro.objects.create(usuario=user, completado=True)
        return DetalleSimulacro.objects.create(
            simulacro=simulacro,
            pregunta=question,
            opcion_seleccionada=option,
            es_correcta=False,
        )

    def test_curricular_metadata_resolves_one_valid_competence(self):
        self.create_failed_official_detail(
            subarea=self.subarea,
            competence='razonar',
        )

        result = resolve_curricular_metadata(
            ProgresoDebilidad.objects.get(usuario=self.student)
        )

        self.assertEqual(result.area, self.area)
        self.assertEqual(result.subarea, self.subarea)
        self.assertEqual(result.competencia, 'razonar')
        self.assertIn('preguntas falladas', result.reasons['competencia'])

    def test_curricular_metadata_rejects_different_source_competences(self):
        self.create_failed_official_detail(subarea=self.subarea, competence='razonar')
        self.create_failed_official_detail(subarea=self.subarea, competence='argumentar')

        result = resolve_curricular_metadata(
            ProgresoDebilidad.objects.get(usuario=self.student)
        )

        self.assertIsNone(result.competencia)
        self.assertIn('diferentes', result.reasons['competencia'])

    def test_curricular_metadata_rejects_competence_outside_catalog(self):
        self.create_failed_official_detail(
            subarea=self.subarea,
            competence='resolver',
        )

        result = resolve_curricular_metadata(
            ProgresoDebilidad.objects.get(usuario=self.student)
        )

        self.assertIsNone(result.competencia)
        self.assertIn('resolver', result.reasons['competencia'])

    def test_curricular_metadata_reports_missing_official_sources(self):
        result = resolve_curricular_metadata(
            ProgresoDebilidad.objects.get(usuario=self.student)
        )

        self.assertIsNone(result.competencia)
        self.assertIn('No hay', result.reasons['competencia'])

    def test_curricular_metadata_resolves_unique_exact_subarea_match(self):
        progress = ProgresoDebilidad.objects.get(usuario=self.student)
        progress.debilidad = '  proporcionalidad  '
        progress.save(update_fields=['debilidad'])
        self.create_failed_official_detail(subarea=self.subarea, competence='modelar')

        result = resolve_curricular_metadata(progress)

        self.assertEqual(result.subarea, self.subarea)
        self.assertEqual(result.competencia, 'modelar')

    def test_curricular_metadata_reports_nonexistent_subarea(self):
        progress = ProgresoDebilidad.objects.create(
            usuario=self.student,
            debilidad='Tema sin subárea',
            area=self.area,
        )
        self.create_failed_official_detail(subarea=self.subarea, competence='modelar')

        result = resolve_curricular_metadata(progress)

        self.assertIsNone(result.subarea)
        self.assertIsNone(result.competencia)
        self.assertIn('No existe una subárea', result.reasons['subarea'])
        self.assertIn('No se puede asociar', result.reasons['competencia'])

    def test_curricular_metadata_reports_ambiguous_duplicate_subareas(self):
        SubArea.objects.create(area=self.area, nombre=self.subarea.nombre)
        progress = ProgresoDebilidad.objects.get(usuario=self.student)

        result = resolve_curricular_metadata(progress)

        self.assertIsNone(result.subarea)
        self.assertIsNone(result.competencia)
        self.assertIn('varias subáreas', result.reasons['subarea'])

    def test_curricular_metadata_supports_general_area_without_subarea(self):
        progress = ProgresoDebilidad.objects.create(
            usuario=self.student,
            debilidad=self.area.nombre,
            area=self.area,
        )
        self.create_failed_official_detail(
            subarea=None,
            competence='analizar',
        )

        result = resolve_curricular_metadata(progress)

        self.assertIsNone(result.subarea)
        self.assertIn('general del área', result.reasons['subarea'])
        self.assertEqual(result.competencia, 'analizar')

    def test_curricular_metadata_ignores_same_area_questions_outside_weakness(self):
        self.create_failed_official_detail(
            subarea=self.subarea,
            competence='razonar',
        )
        unrelated_subarea = SubArea.objects.create(
            area=self.area,
            nombre='Geometría',
        )
        self.create_failed_official_detail(
            subarea=unrelated_subarea,
            competence='argumentar',
        )

        result = resolve_curricular_metadata(
            ProgresoDebilidad.objects.get(usuario=self.student)
        )

        self.assertEqual(result.competencia, 'razonar')

    def test_curricular_metadata_does_not_use_another_users_history(self):
        progress = ProgresoDebilidad.objects.create(
            usuario=self.other_student,
            debilidad=self.subarea.nombre,
            area=self.area,
        )
        self.create_failed_official_detail(
            user=self.student,
            subarea=self.subarea,
            competence='razonar',
        )

        result = resolve_curricular_metadata(progress)

        self.assertIsNone(result.competencia)
        self.assertIn('No hay', result.reasons['competencia'])

    def test_curricular_metadata_reports_missing_progress(self):
        result = resolve_curricular_metadata(None)

        self.assertIsNone(result.area)
        self.assertIsNone(result.subarea)
        self.assertIsNone(result.competencia)
        self.assertTrue(all(result.reasons.values()))