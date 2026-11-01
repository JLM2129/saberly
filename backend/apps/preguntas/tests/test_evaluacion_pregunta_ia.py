from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.utils import timezone

from apps.preguntas.models import (
    Area,
    EvaluacionPreguntaIA,
    IncorporacionPreguntaIA,
    Pregunta,
    PreguntaIA,
)


User = get_user_model()


class EvaluacionPreguntaIATests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='evaluation@test.com',
            password='test-password',
        )
        self.area = Area.objects.create(nombre='Área de evaluación')
        self.pregunta_ia = PreguntaIA.objects.create(
            usuario=self.user,
            debilidad_objetivo='Debilidad de prueba',
            area=self.area,
            enunciado='Pregunta IA evaluable',
        )

    def create_evaluation(self, **overrides):
        values = {
            'pregunta_ia': self.pregunta_ia,
            'decision': 'review',
            'evaluator_version': 'evaluator-1',
            'content_digest': 'a' * 64,
        }
        values.update(overrides)
        return EvaluacionPreguntaIA.objects.create(**values)

    def test_creates_evaluation_and_links_it_to_source(self):
        before_create = timezone.now()

        evaluation = self.create_evaluation(
            decision='approved',
            resultado_estructural='approved',
            resultado_determinista='approved',
        )

        self.assertEqual(evaluation.pregunta_ia, self.pregunta_ia)
        self.assertIn(evaluation, self.pregunta_ia.evaluaciones.all())
        self.assertGreaterEqual(evaluation.evaluada_at, before_create)

    def test_preserves_multiple_evaluations_and_different_results(self):
        first = self.create_evaluation(
            decision='review',
            resultado_estructural='approved',
            evaluator_version='evaluator-1',
        )
        second = self.create_evaluation(
            decision='approved',
            resultado_estructural='approved',
            resultado_determinista='approved',
            evaluator_version='evaluator-2',
            content_digest='b' * 64,
        )

        self.assertEqual(self.pregunta_ia.evaluaciones.count(), 2)
        first.refresh_from_db()
        self.assertEqual(first.decision, 'review')
        self.assertEqual(first.evaluator_version, 'evaluator-1')
        self.assertEqual(second.decision, 'approved')

    def test_preserves_policy_versions_per_evaluation(self):
        first = self.create_evaluation(
            calidad_policy_version='quality-1',
            curricular_policy_version='curriculum-1',
            duplicados_policy_version='duplicates-1',
            elegibilidad_policy_version='eligibility-1',
        )
        second = self.create_evaluation(
            calidad_policy_version='quality-2',
            curricular_policy_version='curriculum-2',
            duplicados_policy_version='duplicates-2',
            elegibilidad_policy_version='eligibility-2',
            evaluator_version='evaluator-2',
            content_digest='b' * 64,
        )

        first.refresh_from_db()
        self.assertEqual(first.calidad_policy_version, 'quality-1')
        self.assertEqual(second.calidad_policy_version, 'quality-2')
        self.assertEqual(first.curricular_policy_version, 'curriculum-1')
        self.assertEqual(second.duplicados_policy_version, 'duplicates-2')
        self.assertEqual(second.elegibilidad_policy_version, 'eligibility-2')

    def test_stores_and_loads_json_results_reasons_and_uncertainty(self):
        evaluation = self.create_evaluation(
            resultados_detallados={
                'required_fields': {'result': 'approved'},
                'option_count': {'expected': 4, 'actual': 4},
            },
            razones_aprobacion=['Estructura conforme'],
            razones_rechazo=[],
            advertencias=['Evaluación pedagógica no ejecutada'],
            incertidumbres=['Competencia curricular desconocida'],
            observaciones=['Requiere clasificación posterior'],
        )

        evaluation.refresh_from_db()
        self.assertEqual(
            evaluation.resultados_detallados['option_count']['actual'],
            4,
        )
        self.assertEqual(evaluation.razones_aprobacion, ['Estructura conforme'])
        self.assertEqual(evaluation.razones_rechazo, [])
        self.assertEqual(
            evaluation.incertidumbres,
            ['Competencia curricular desconocida'],
        )
        self.assertEqual(
            evaluation.observaciones,
            ['Requiere clasificación posterior'],
        )

    def test_stores_content_digest(self):
        digest = 'c' * 64

        evaluation = self.create_evaluation(content_digest=digest)

        evaluation.refresh_from_db()
        self.assertEqual(evaluation.content_digest, digest)

    def test_database_rejects_invalid_general_decision(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.create_evaluation(decision='pending')

    def test_database_rejects_invalid_dimension_result(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.create_evaluation(resultado_pedagogico='unknown')

    def test_unassessed_and_uncertain_dimensions_are_not_implicitly_approved(self):
        evaluation = self.create_evaluation(
            resultado_estructural='pending',
            resultado_determinista='not_applicable',
            resultado_pedagogico='review',
            resultado_curricular='pending',
            resultado_duplicados='review',
        )

        evaluation.refresh_from_db()
        self.assertEqual(evaluation.resultado_estructural, 'pending')
        self.assertEqual(evaluation.resultado_determinista, 'not_applicable')
        self.assertEqual(evaluation.resultado_pedagogico, 'review')
        self.assertEqual(evaluation.resultado_curricular, 'pending')
        self.assertEqual(evaluation.resultado_duplicados, 'review')

    def test_orm_updates_and_deletes_are_rejected(self):
        evaluation = self.create_evaluation()

        with self.assertRaises(ValidationError):
            evaluation.decision = 'approved'
            evaluation.save()

        with self.assertRaises(ValidationError):
            EvaluacionPreguntaIA.objects.filter(pk=evaluation.pk).update(
                decision='approved',
            )

        with self.assertRaises(ValidationError):
            EvaluacionPreguntaIA.objects.filter(pk=evaluation.pk).delete()

        with self.assertRaises(ValidationError):
            evaluation.delete()

    def test_source_cannot_be_deleted_while_evaluation_exists(self):
        self.create_evaluation()

        with self.assertRaises(ProtectedError):
            self.pregunta_ia.delete()

    def test_existing_question_and_incorporation_models_remain_compatible(self):
        official_question = Pregunta.objects.create(
            area=self.area,
            enunciado='Pregunta oficial incorporada',
            active=False,
        )
        incorporation = IncorporacionPreguntaIA.objects.create(
            pregunta_ia=self.pregunta_ia,
            pregunta=official_question,
        )

        evaluation = self.create_evaluation()

        self.assertEqual(incorporation.pregunta_ia, evaluation.pregunta_ia)
        self.assertFalse(official_question.active)
        self.assertEqual(self.pregunta_ia.evaluaciones.count(), 1)

    def test_saving_source_or_creating_incorporation_does_not_create_evaluation(self):
        self.pregunta_ia.debilidad_objetivo = 'Otra debilidad'
        self.pregunta_ia.save(update_fields=['debilidad_objetivo'])
        self.assertEqual(EvaluacionPreguntaIA.objects.count(), 0)

        official_question = Pregunta.objects.create(
            area=self.area,
            enunciado='Pregunta oficial de prueba',
            active=False,
        )
        IncorporacionPreguntaIA.objects.create(
            pregunta_ia=self.pregunta_ia,
            pregunta=official_question,
        )

        self.assertEqual(EvaluacionPreguntaIA.objects.count(), 0)
