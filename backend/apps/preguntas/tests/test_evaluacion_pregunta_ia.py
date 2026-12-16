from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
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
    PERSISTED_EVALUATION_FIELDS = (
        'decision',
        'evaluator_version',
        'evaluator_user_id',
        'evaluator_provider',
        'evaluator_model',
        'evaluator_component',
        'provenance_contract_version',
    )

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
            'evaluator_type': 'ai',
            'evaluator_provider': 'test-provider',
            'evaluator_model': 'test-model',
            'evaluator_version': 'evaluator-1',
            'calidad_policy_version': 'default-quality-v1',
            'curricular_policy_version': 'default-curriculum-v1',
            'duplicados_policy_version': 'default-duplicates-v1',
            'elegibilidad_policy_version': 'default-eligibility-v1',
            'content_digest': 'a' * 64,
        }
        values.update(overrides)
        return EvaluacionPreguntaIA.objects.create(**values)

    def persisted_evaluation_values(self, evaluation):
        return EvaluacionPreguntaIA.objects.filter(pk=evaluation.pk).values(
            *self.PERSISTED_EVALUATION_FIELDS
        ).get()

    def test_creates_evaluation_and_links_it_to_source(self):
        before_create = timezone.now()

        evaluation = self.create_evaluation(
            decision='approved',
            resultado_estructural='approved',
            resultado_determinista='approved',
            resultado_pedagogico='approved',
            resultado_curricular='not_applicable',
            resultado_duplicados='approved',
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
            resultado_pedagogico='approved',
            resultado_curricular='not_applicable',
            resultado_duplicados='approved',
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

    def test_bulk_create_inserts_new_evaluations(self):
        new_evaluation = EvaluacionPreguntaIA(
            pregunta_ia=self.pregunta_ia,
            decision='review',
            evaluator_type='human',
            evaluator_user=self.user,
            evaluator_version='human-reviewer-01',
            content_digest='d' * 64,
        )

        inserted = EvaluacionPreguntaIA.objects.bulk_create([new_evaluation])

        self.assertEqual(len(inserted), 1)
        self.assertEqual(EvaluacionPreguntaIA.objects.count(), 1)
        persisted = EvaluacionPreguntaIA.objects.get(pk=inserted[0].pk)
        self.assertEqual(persisted.content_digest, 'd' * 64)
        self.assertEqual(persisted.provenance_contract_version, 1)
        self.assertEqual(persisted.evaluator_user, self.user)

    def test_new_human_evaluation_requires_a_persisted_evaluator(self):
        with self.assertRaises(ValidationError):
            self.create_evaluation(evaluator_type='human')

        self.assertEqual(EvaluacionPreguntaIA.objects.count(), 0)

        evaluation = self.create_evaluation(
            evaluator_type='human',
            evaluator_user=self.user,
        )
        persisted = EvaluacionPreguntaIA.objects.get(pk=evaluation.pk)
        self.assertEqual(persisted.evaluator_user, self.user)
        self.assertEqual(persisted.provenance_contract_version, 1)

    def test_new_ai_evaluation_requires_provider_and_model(self):
        with self.assertRaises(ValidationError):
            self.create_evaluation(
                evaluator_type='ai',
                evaluator_provider='',
                evaluator_model='model-x',
            )
        self.assertEqual(EvaluacionPreguntaIA.objects.count(), 0)

        with self.assertRaises(ValidationError):
            self.create_evaluation(
                evaluator_type='ai',
                evaluator_provider='provider-x',
                evaluator_model='',
            )
        self.assertEqual(EvaluacionPreguntaIA.objects.count(), 0)

        with self.assertRaises(ValidationError):
            self.create_evaluation(
                evaluator_type='ai',
                evaluator_provider='   ',
                evaluator_model='model-x',
            )
        self.assertEqual(EvaluacionPreguntaIA.objects.count(), 0)

        evaluation = self.create_evaluation(
            evaluator_type='ai',
            evaluator_provider='google',
            evaluator_model='gemini-2.5-flash',
        )
        persisted = EvaluacionPreguntaIA.objects.get(pk=evaluation.pk)
        self.assertEqual(persisted.evaluator_provider, 'google')
        self.assertEqual(persisted.evaluator_model, 'gemini-2.5-flash')
        self.assertEqual(persisted.provenance_contract_version, 1)

    def test_new_deterministic_evaluation_requires_a_component(self):
        with self.assertRaises(ValidationError):
            self.create_evaluation(evaluator_type='deterministic')
        self.assertEqual(EvaluacionPreguntaIA.objects.count(), 0)

        with self.assertRaises(ValidationError):
            self.create_evaluation(
                evaluator_type='deterministic',
                evaluator_component='   ',
            )
        self.assertEqual(EvaluacionPreguntaIA.objects.count(), 0)

        evaluation = self.create_evaluation(
            evaluator_type='deterministic',
            evaluator_component='quality_gate',
        )
        persisted = EvaluacionPreguntaIA.objects.get(pk=evaluation.pk)
        self.assertEqual(persisted.evaluator_component, 'quality_gate')
        self.assertEqual(persisted.provenance_contract_version, 1)

    def test_historical_evaluation_without_provenance_remains_loadable(self):
        historical = EvaluacionPreguntaIA(
            pregunta_ia=self.pregunta_ia,
            decision='review',
            evaluator_type='human',
            evaluator_version='legacy-evaluator',
            provenance_contract_version=None,
        )
        models.QuerySet.bulk_create(EvaluacionPreguntaIA.objects.all(), [historical])

        persisted = EvaluacionPreguntaIA.objects.get(pk=historical.pk)
        self.assertIsNone(persisted.provenance_contract_version)
        self.assertIsNone(persisted.evaluator_user_id)
        self.assertEqual(persisted.evaluator_provider, '')
        self.assertEqual(persisted.evaluator_model, '')
        self.assertEqual(persisted.evaluator_component, '')

    def test_database_rejects_missing_provenance_for_versioned_evaluation(self):
        evaluation = self.create_evaluation(
            evaluator_type='ai',
            evaluator_provider='google',
            evaluator_model='gemini-2.5-flash',
        )
        original_values = self.persisted_evaluation_values(evaluation)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                models.QuerySet.update(
                    EvaluacionPreguntaIA.objects.filter(pk=evaluation.pk),
                    evaluator_provider='   ',
                )

        self.assertEqual(self.persisted_evaluation_values(evaluation), original_values)

    def test_bulk_create_update_conflicts_is_rejected(self):
        original = self.create_evaluation(
            decision='review',
            evaluator_type='deterministic',
            evaluator_version='rule-v1',
            evaluator_component='test-rules',
            content_digest='e' * 64,
        )

        original_values = self.persisted_evaluation_values(original)

        with self.assertRaises(ValidationError):
            EvaluacionPreguntaIA.objects.bulk_create(
                [
                    EvaluacionPreguntaIA(
                        pk=original.pk,
                        pregunta_ia=self.pregunta_ia,
                        decision='approved',
                        evaluator_type='deterministic',
                        evaluator_version='rule-v2',
                        content_digest='f' * 64,
                    )
                ],
                update_conflicts=True,
            )

        self.assertEqual(self.persisted_evaluation_values(original), original_values)

    def test_content_digest_requires_sha256_hex_format(self):
        with self.assertRaises(ValidationError):
            self.create_evaluation(content_digest='g' * 63)

        with self.assertRaises(ValidationError):
            self.create_evaluation(content_digest='h' * 65)

        with self.assertRaises(ValidationError):
            self.create_evaluation(content_digest='z' * 64)

        with self.assertRaises(ValidationError):
            self.create_evaluation(content_digest='1234567890abcdef' * 4 + 'g')

        evaluation = self.create_evaluation(content_digest='ABCDEF1234567890' * 4)
        self.assertEqual(len(evaluation.content_digest), 64)
        self.assertTrue(all(ch in '0123456789abcdefABCDEF' for ch in evaluation.content_digest))

    def test_approved_decision_requires_approved_dimensions(self):
        with self.assertRaises(ValidationError):
            self.create_evaluation(
                decision='approved',
                resultado_estructural='approved',
                resultado_determinista='approved',
                resultado_pedagogico='pending',
                resultado_curricular='approved',
                resultado_duplicados='approved',
            )

        with self.assertRaises(ValidationError):
            self.create_evaluation(
                decision='approved',
                resultado_estructural='approved',
                resultado_determinista='approved',
                resultado_pedagogico='approved',
                resultado_curricular='approved',
                resultado_duplicados='review',
            )

        evaluation = self.create_evaluation(
            decision='approved',
            resultado_estructural='approved',
            resultado_determinista='approved',
            resultado_pedagogico='approved',
            resultado_curricular='not_applicable',
            resultado_duplicados='approved',
        )
        self.assertEqual(evaluation.decision, 'approved')

    def test_rejected_decision_requires_a_rejected_dimension(self):
        with self.assertRaises(ValidationError):
            self.create_evaluation(
                decision='rejected',
                resultado_estructural='approved',
                resultado_determinista='approved',
                resultado_pedagogico='pending',
                resultado_curricular='not_applicable',
                resultado_duplicados='approved',
            )

        evaluation = self.create_evaluation(
            decision='rejected',
            resultado_estructural='approved',
            resultado_determinista='approved',
            resultado_pedagogico='rejected',
            resultado_curricular='not_applicable',
            resultado_duplicados='approved',
        )
        self.assertEqual(evaluation.decision, 'rejected')

    def test_review_decision_allows_pending_dimensions(self):
        evaluation = self.create_evaluation(
            decision='review',
            resultado_estructural='pending',
            resultado_determinista='review',
            resultado_pedagogico='pending',
            resultado_curricular='not_applicable',
            resultado_duplicados='review',
        )
        self.assertEqual(evaluation.decision, 'review')

    def test_evaluator_type_is_stored_for_provenance(self):
        evaluation = self.create_evaluation(
            evaluator_type='human',
            evaluator_version='manual-v3',
            evaluator_user=self.user,
        )
        self.assertEqual(evaluation.evaluator_type, 'human')
        self.assertEqual(evaluation.evaluator_version, 'manual-v3')
        self.assertEqual(evaluation.evaluator_user, self.user)

    def test_provenance_metadata_is_recorded_per_evaluator_type(self):
        deterministic = self.create_evaluation(
            evaluator_type='deterministic',
            evaluator_version='rule-v7',
            evaluator_component='rule__quality_gate',
        )
        self.assertEqual(deterministic.evaluator_component, 'rule__quality_gate')

        ai_eval = self.create_evaluation(
            evaluator_type='ai',
            evaluator_version='gemini-2.5-flash',
            evaluator_provider='google',
            evaluator_model='gemini-2.5-flash',
        )
        self.assertEqual(ai_eval.evaluator_provider, 'google')
        self.assertEqual(ai_eval.evaluator_model, 'gemini-2.5-flash')

        human_eval = self.create_evaluation(
            evaluator_type='human',
            evaluator_version='manual-v9',
            evaluator_user=self.user,
        )
        self.assertEqual(human_eval.evaluator_user, self.user)

    def test_approved_evaluation_requires_policy_versions(self):
        base = {
            'decision': 'approved',
            'resultado_estructural': 'approved',
            'resultado_determinista': 'approved',
            'resultado_pedagogico': 'approved',
            'resultado_curricular': 'approved',
            'resultado_duplicados': 'approved',
            'calidad_policy_version': 'quality-v1',
            'curricular_policy_version': 'curriculum-v1',
            'duplicados_policy_version': 'duplicates-v1',
            'elegibilidad_policy_version': 'eligibility-v1',
        }

        with self.assertRaises(ValidationError):
            self.create_evaluation(**{**base, 'calidad_policy_version': ''})

        with self.assertRaises(ValidationError):
            self.create_evaluation(**{**base, 'curricular_policy_version': '   '})

        with self.assertRaises(ValidationError):
            self.create_evaluation(**{**base, 'duplicados_policy_version': ''})

        with self.assertRaises(ValidationError):
            self.create_evaluation(**{**base, 'elegibilidad_policy_version': ''})

        evaluation = self.create_evaluation(**base)
        self.assertEqual(evaluation.decision, 'approved')
        self.assertEqual(evaluation.calidad_policy_version, 'quality-v1')

    def test_rejected_and_review_evaluations_keep_compatibility_with_incomplete_policy_metadata(self):
        rejected = self.create_evaluation(
            decision='rejected',
            resultado_estructural='rejected',
            resultado_determinista='approved',
            resultado_pedagogico='approved',
            resultado_curricular='approved',
            resultado_duplicados='approved',
            calidad_policy_version='',
            curricular_policy_version='',
            duplicados_policy_version='',
            elegibilidad_policy_version='',
        )
        self.assertEqual(rejected.decision, 'rejected')

        review = self.create_evaluation(
            decision='review',
            resultado_estructural='pending',
            resultado_determinista='review',
            resultado_pedagogico='pending',
            resultado_curricular='not_applicable',
            resultado_duplicados='review',
            calidad_policy_version='',
            curricular_policy_version='',
            duplicados_policy_version='',
            elegibilidad_policy_version='',
        )
        self.assertEqual(review.decision, 'review')

    def test_database_rejects_invalid_general_decision(self):
        with self.assertRaises(ValidationError):
            self.create_evaluation(decision='pending')

    def test_database_rejects_invalid_dimension_result(self):
        with self.assertRaises(ValidationError):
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
        original_values = self.persisted_evaluation_values(evaluation)

        changed_instance = EvaluacionPreguntaIA.objects.get(pk=evaluation.pk)
        changed_instance.decision = 'approved'
        with self.assertRaises(ValidationError):
            changed_instance.save()
        self.assertEqual(self.persisted_evaluation_values(evaluation), original_values)

        with self.assertRaises(ValidationError):
            EvaluacionPreguntaIA.objects.filter(pk=evaluation.pk).update(
                decision='approved',
            )
        self.assertEqual(self.persisted_evaluation_values(evaluation), original_values)

        changed_instance = EvaluacionPreguntaIA.objects.get(pk=evaluation.pk)
        changed_instance.evaluator_version = 'changed-version'
        with self.assertRaises(ValidationError):
            EvaluacionPreguntaIA.objects.bulk_update(
                [changed_instance],
                ['evaluator_version'],
            )
        self.assertEqual(self.persisted_evaluation_values(evaluation), original_values)

        changed_instance = EvaluacionPreguntaIA.objects.get(pk=evaluation.pk)
        with self.assertRaises(ValidationError):
            changed_instance.delete()
        self.assertEqual(self.persisted_evaluation_values(evaluation), original_values)

        with self.assertRaises(ValidationError):
            EvaluacionPreguntaIA.objects.filter(pk=evaluation.pk).delete()
        self.assertEqual(self.persisted_evaluation_values(evaluation), original_values)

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
