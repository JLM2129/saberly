from django.contrib.auth import get_user_model
from django.db import DatabaseError, IntegrityError, transaction
from django.test import TestCase
from django.test import override_settings
from unittest.mock import patch
from rest_framework.test import APIClient

from apps.preguntas.models import Area, Contexto, OpcionRespuesta, OpcionRespuestaIA, Pregunta, PreguntaIA
from apps.preguntas.models import IncorporacionPreguntaIA
from apps.users.models import Institution, InstitutionMembership
from apps.preguntas.services.question_lifecycle import find_question_duplicate
from apps.simulacros.models import DetalleSimulacro, Simulacro


User = get_user_model()


class QuestionBankIsolationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.area = Area.objects.create(nombre='Ciencias')
        self.school_a = Institution.objects.create(name='Colegio A')
        self.school_b = Institution.objects.create(name='Colegio B')
        self.student_a = User.objects.create_user(email='student-a@test.com', password='pw')
        self.student_b = User.objects.create_user(email='student-b@test.com', password='pw')
        self.teacher_a = User.objects.create_user(email='teacher-a@test.com', password='pw', is_teacher=True)
        self.teacher_b = User.objects.create_user(email='teacher-b@test.com', password='pw', is_teacher=True)
        InstitutionMembership.objects.create(institution=self.school_a, user=self.student_a, role='student')
        InstitutionMembership.objects.create(institution=self.school_b, user=self.student_b, role='student')
        InstitutionMembership.objects.create(institution=self.school_a, user=self.teacher_a, role='teacher')
        InstitutionMembership.objects.create(institution=self.school_b, user=self.teacher_b, role='teacher')

    def create_ai_question(self, owner, text):
        question = PreguntaIA.objects.create(
            usuario=owner,
            debilidad_objetivo='Fotosíntesis',
            area=self.area,
            enunciado=text,
        )
        OpcionRespuestaIA.objects.create(pregunta_ia=question, texto='A', es_correcta=True)
        return question

    def create_institutional_question(self, institution, text):
        question = Pregunta.objects.create(
            area=self.area,
            enunciado=text,
            scope='institutional',
            origin='teacher',
            institution=institution,
            institutional_status='published',
            active=True,
        )
        OpcionRespuesta.objects.create(pregunta=question, texto='A', es_correcta=True)
        return question

    def test_student_personal_bank_is_owner_scoped(self):
        owned = self.create_ai_question(self.student_a, 'Pregunta personal A')
        self.create_ai_question(self.student_b, 'Pregunta personal B')

        self.client.force_authenticate(self.student_a)
        response = self.client.get('/api/preguntas/banco-personal/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['id'] for item in response.data], [owned.pk])
        self.assertNotIn('es_correcta', response.data[0]['opciones'][0])

    def test_official_bank_hides_general_questions_pending_eligibility(self):
        Pregunta.objects.create(area=self.area, enunciado='General pendiente', eligibility_status='pending')
        eligible = Pregunta.objects.create(area=self.area, enunciado='General elegible', eligibility_status='eligible')

        self.client.force_authenticate(self.student_a)
        response = self.client.get('/api/preguntas/banco/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['id'] for item in response.data], [eligible.pk])

    def test_institutional_bank_is_scoped_to_membership_and_general_is_shared(self):
        general = Pregunta.objects.create(area=self.area, enunciado='Pregunta general', eligibility_status='eligible')
        school_a_question = self.create_institutional_question(self.school_a, 'Pregunta A')
        self.create_institutional_question(self.school_b, 'Pregunta B')

        self.client.force_authenticate(self.student_a)
        response_a = self.client.get('/api/preguntas/banco/')
        self.assertEqual(response_a.status_code, 200)
        visible_a = {item['id'] for item in response_a.data}
        self.assertIn(general.pk, visible_a)
        self.assertIn(school_a_question.pk, visible_a)
        self.assertNotIn(Pregunta.objects.get(enunciado='Pregunta B').pk, visible_a)

        self.client.force_authenticate(self.student_b)
        response_b = self.client.get('/api/preguntas/banco/')
        self.assertEqual(response_b.status_code, 200)
        visible_b = {item['id'] for item in response_b.data}
        self.assertIn(general.pk, visible_b)
        self.assertNotIn(school_a_question.pk, visible_b)

    def test_teacher_creation_publishes_only_to_own_institution(self):
        self.client.force_authenticate(self.teacher_a)
        response = self.client.post('/api/preguntas/teacher/', {
            'area': self.area.pk,
            'enunciado': '¿Qué orgánulo transforma energía luminosa?',
            'tipo': 'seleccion_unica',
            'dificultad': 'media',
            'competencia': 'interpretar',
            'explicacion': 'La explicación de prueba.',
            'opciones': [
                {'texto': 'Cloroplasto', 'es_correcta': True, 'orden': 0},
                {'texto': 'Mitocondria', 'es_correcta': False, 'orden': 1},
                {'texto': 'Ribosoma', 'es_correcta': False, 'orden': 2},
                {'texto': 'Núcleo', 'es_correcta': False, 'orden': 3},
            ],
        }, format='json')

        self.assertEqual(response.status_code, 201, response.data)
        question = Pregunta.objects.get(pk=response.data['id'])
        self.assertEqual(question.scope, 'institutional')
        self.assertEqual(question.institution, self.school_a)
        self.assertEqual(question.created_by, self.teacher_a)
        self.assertEqual(question.institutional_status, 'published')
        self.assertEqual(question.eligibility_status, 'pending')
        self.assertFalse(question.promocionada if hasattr(question, 'promocionada') else False)

    def test_invalid_teacher_question_does_not_persist(self):
        self.client.force_authenticate(self.teacher_a)
        response = self.client.post('/api/preguntas/teacher/', {
            'area': self.area.pk,
            'enunciado': 'Pregunta inválida',
            'tipo': 'seleccion_unica',
            'dificultad': 'media',
            'competencia': 'interpretar',
            'opciones': [
                {'texto': 'Duplicada', 'es_correcta': True, 'orden': 0},
                {'texto': 'Duplicada', 'es_correcta': False, 'orden': 1},
                {'texto': 'Otra', 'es_correcta': False, 'orden': 2},
                {'texto': 'Última', 'es_correcta': False, 'orden': 3},
            ],
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Pregunta.objects.filter(enunciado='Pregunta inválida').exists())

    def test_teacher_option_boolean_type_is_not_coerced_from_string(self):
        self.client.force_authenticate(self.teacher_a)
        response = self.client.post('/api/preguntas/teacher/', {
            'area': self.area.pk,
            'enunciado': 'Pregunta con tipo inválido',
            'tipo': 'seleccion_unica',
            'dificultad': 'media',
            'competencia': 'interpretar',
            'explicacion': 'Explicación.',
            'opciones': [
                {'texto': 'A', 'es_correcta': 'true', 'orden': 0},
                {'texto': 'B', 'es_correcta': False, 'orden': 1},
                {'texto': 'C', 'es_correcta': False, 'orden': 2},
                {'texto': 'D', 'es_correcta': False, 'orden': 3},
            ],
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Pregunta.objects.filter(enunciado='Pregunta con tipo inválido').exists())

    def test_database_rejects_institutional_question_without_teacher_origin(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Pregunta.objects.create(
                    area=self.area,
                    enunciado='Pregunta sin origen institucional',
                    scope='institutional',
                    institution=self.school_a,
                    origin=None,
                )

        self.assertFalse(Pregunta.objects.filter(enunciado='Pregunta sin origen institucional').exists())

    def test_institutional_near_duplicate_is_published_locally_but_marked_for_review(self):
        self.client.force_authenticate(self.teacher_a)
        payload = {
            'area': self.area.pk,
            'enunciado': '¿Qué orgánulo transforma energía luminosa?',
            'tipo': 'seleccion_unica',
            'dificultad': 'media',
            'competencia': 'interpretar',
            'explicacion': 'Explicación.',
            'opciones': [
                {'texto': 'Cloroplasto', 'es_correcta': True, 'orden': 0},
                {'texto': 'Mitocondria', 'es_correcta': False, 'orden': 1},
                {'texto': 'Ribosoma', 'es_correcta': False, 'orden': 2},
                {'texto': 'Núcleo', 'es_correcta': False, 'orden': 3},
            ],
        }
        first = self.client.post('/api/preguntas/teacher/', payload, format='json')
        self.assertEqual(first.status_code, 201, first.data)
        payload['enunciado'] = '¿Que organulo transforma energia luminosa?'

        second = self.client.post('/api/preguntas/teacher/', payload, format='json')

        self.assertEqual(second.status_code, 201, second.data)
        self.assertEqual(second.data['duplicate_status'], 'POSIBLE_DUPLICADO')
        self.assertIn('review_warning', second.data)
        question = Pregunta.objects.get(pk=second.data['id'])
        self.assertEqual(question.institutional_status, 'published')
        self.assertEqual(question.eligibility_status, 'review')

    def test_removed_membership_revokes_institution_access(self):
        institutional = self.create_institutional_question(self.school_a, 'Pregunta A privada')
        self.client.force_authenticate(self.student_a)
        self.assertEqual(self.client.get('/api/preguntas/banco/').status_code, 200)
        InstitutionMembership.objects.filter(user=self.student_a, institution=self.school_a).delete()

        response = self.client.get('/api/preguntas/banco/')

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(institutional.pk, {item['id'] for item in response.data})

    def test_removed_membership_hides_old_institution_content_in_simulacro_history(self):
        institutional = self.create_institutional_question(self.school_a, 'Pregunta histórica privada A')
        option = institutional.opciones.get()
        simulacro = Simulacro.objects.create(usuario=self.student_a, completado=True)
        DetalleSimulacro.objects.create(
            simulacro=simulacro,
            pregunta=institutional,
            opcion_seleccionada=option,
            es_correcta=True,
        )
        InstitutionMembership.objects.filter(user=self.student_a, institution=self.school_a).delete()
        self.client.force_authenticate(self.student_a)

        response = self.client.get('/api/simulacros/historial/')

        self.assertEqual(response.status_code, 200)
        detail = response.data[0]['detalles'][0]
        self.assertIsNone(detail['pregunta'])
        self.assertIsNone(detail['opcion_seleccionada'])
        self.assertNotIn('es_correcta', detail)

    def test_simulacro_generation_does_not_use_another_institutions_questions(self):
        self.create_institutional_question(self.school_b, 'Pregunta solamente del colegio B')
        self.client.force_authenticate(self.student_a)

        response = self.client.post('/api/simulacros/generar/', {'tipo': '20%'}, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['error'], 'No hay preguntas disponibles para generar el simulacro.')

    def test_teacher_workshop_does_not_include_other_institution_questions(self):
        general = Pregunta.objects.create(
            area=self.area,
            enunciado='Pregunta general para taller',
            eligibility_status='eligible',
        )
        own = self.create_institutional_question(self.school_a, 'Pregunta del taller A')
        other = self.create_institutional_question(self.school_b, 'Pregunta privada del taller B')
        self.client.force_authenticate(self.teacher_a)

        response = self.client.post('/api/estadisticas/docente/generar-taller-refuerzo/', {}, format='json')

        self.assertEqual(response.status_code, 200)
        returned_ids = {item['id'] for item in response.data['preguntas']}
        self.assertIn(general.pk, returned_ids)
        self.assertIn(own.pk, returned_ids)
        self.assertNotIn(other.pk, returned_ids)

    def test_exact_duplicate_uses_unicode_case_spacing_and_punctuation_normalization(self):
        existing = Pregunta.objects.create(
            area=self.area,
            enunciado='  ¿QUÉ   orgánulo transforma energía luminosa?  ',
        )
        for index, option in enumerate(['Cloroplasto', 'Mitocondria', 'Ribosoma', 'Núcleo']):
            OpcionRespuesta.objects.create(
                pregunta=existing,
                texto=option,
                es_correcta=index == 0,
                orden=index,
            )
        candidate = {
            'enunciado': 'qué orgánulo transforma energía luminosa',
            'opciones': [
                {'texto': 'Cloroplasto', 'es_correcta': True},
                {'texto': 'Mitocondria', 'es_correcta': False},
                {'texto': 'Ribosoma', 'es_correcta': False},
                {'texto': 'Núcleo', 'es_correcta': False},
            ],
        }

        result = find_question_duplicate(candidate, scope='general')

        self.assertEqual(result['code'], 'DUPLICADO_EXACTO')
        self.assertEqual(result['similarity'], 1.0)

    @override_settings(QUESTION_NEAR_DUPLICATE_THRESHOLD=0.92)
    def test_legitimate_reformulation_is_not_rejected_as_exact_or_near_duplicate(self):
        existing = Pregunta.objects.create(
            area=self.area,
            enunciado='¿Cuál es la función principal de los cloroplastos en las células vegetales?',
        )
        for index, option in enumerate(['Fotosíntesis', 'Respiración', 'Digestión', 'Fermentación']):
            OpcionRespuesta.objects.create(
                pregunta=existing,
                texto=option,
                es_correcta=index == 0,
                orden=index,
            )
        reformulation = {
            'enunciado': '¿Qué proceso realizan los cloroplastos para transformar la energía luminosa en energía química?',
            'opciones': [
                {'texto': 'Fotosíntesis', 'es_correcta': True},
                {'texto': 'Respiración', 'es_correcta': False},
                {'texto': 'Digestión', 'es_correcta': False},
                {'texto': 'Fermentación', 'es_correcta': False},
            ],
        }

        result = find_question_duplicate(reformulation, scope='general')

        self.assertEqual(result['code'], 'PREGUNTA_NUEVA')

    def test_same_stem_with_changed_options_requires_duplicate_review(self):
        existing = Pregunta.objects.create(
            area=self.area,
            enunciado='¿Qué orgánulo transforma energía luminosa?',
        )
        for index, option in enumerate(['Cloroplasto', 'Mitocondria', 'Ribosoma', 'Núcleo']):
            OpcionRespuesta.objects.create(
                pregunta=existing,
                texto=option,
                es_correcta=index == 0,
                orden=index,
            )
        candidate = {
            'enunciado': existing.enunciado,
            'opciones': [
                {'texto': 'Cloroplasto', 'es_correcta': True},
                {'texto': 'Vacuola', 'es_correcta': False},
                {'texto': 'Ribosoma', 'es_correcta': False},
                {'texto': 'Núcleo', 'es_correcta': False},
            ],
        }

        result = find_question_duplicate(candidate, scope='general')

        self.assertEqual(result['code'], 'POSIBLE_DUPLICADO')
        self.assertEqual(result['similarity'], 1.0)

    def test_teacher_cannot_edit_another_institution_question(self):
        question = self.create_institutional_question(self.school_b, 'Pregunta del colegio B')
        question.created_by = self.teacher_b
        question.save(update_fields=['created_by'])
        self.client.force_authenticate(self.teacher_a)

        response = self.client.patch(
            f'/api/preguntas/teacher/{question.pk}/',
            {'enunciado': 'Texto alterado'},
            format='json',
        )

        self.assertEqual(response.status_code, 404)
        question.refresh_from_db()
        self.assertEqual(question.enunciado, 'Pregunta del colegio B')

    def test_student_cannot_modify_general_question(self):
        question = Pregunta.objects.create(
            area=self.area,
            enunciado='Pregunta general inmutable para estudiante',
        )
        self.client.force_authenticate(self.student_a)

        response = self.client.patch(
            f'/api/preguntas/banco/{question.pk}/',
            {'enunciado': 'Texto alterado'},
            format='json',
        )

        self.assertEqual(response.status_code, 405)
        question.refresh_from_db()
        self.assertEqual(question.enunciado, 'Pregunta general inmutable para estudiante')

    def test_teacher_with_multiple_memberships_must_select_institution(self):
        InstitutionMembership.objects.create(
            institution=self.school_b,
            user=self.teacher_a,
            role='teacher',
        )
        self.client.force_authenticate(self.teacher_a)
        payload = {
            'area': self.area.pk,
            'enunciado': '¿Qué orgánulo realiza fotosíntesis?',
            'tipo': 'seleccion_unica',
            'dificultad': 'media',
            'competencia': 'interpretar',
            'explicacion': 'Los cloroplastos realizan la fotosíntesis.',
            'opciones': [
                {'texto': 'Cloroplasto', 'es_correcta': True, 'orden': 0},
                {'texto': 'Mitocondria', 'es_correcta': False, 'orden': 1},
                {'texto': 'Ribosoma', 'es_correcta': False, 'orden': 2},
                {'texto': 'Núcleo', 'es_correcta': False, 'orden': 3},
            ],
        }

        ambiguous = self.client.post('/api/preguntas/teacher/', payload, format='json')
        self.assertEqual(ambiguous.status_code, 400)
        self.assertFalse(Pregunta.objects.filter(enunciado=payload['enunciado']).exists())
        foreign = self.client.post(
            '/api/preguntas/teacher/',
            {**payload, 'institution_id': self.school_a.pk + self.school_b.pk + 100},
            format='json',
        )
        self.assertEqual(foreign.status_code, 400)
        self.assertFalse(Pregunta.objects.filter(enunciado=payload['enunciado']).exists())
        selected = self.client.post(
            '/api/preguntas/teacher/',
            {**payload, 'institution_id': self.school_b.pk},
            format='json',
        )

        self.assertEqual(selected.status_code, 201, selected.data)
        self.assertEqual(Pregunta.objects.get(pk=selected.data['id']).institution, self.school_b)


class QuestionBankPromotionTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.area = Area.objects.create(nombre='Biología')
        self.institution = Institution.objects.create(name='Colegio de promoción')
        self.teacher = User.objects.create_user(
            email='promotion-teacher@test.com', password='pw', is_teacher=True,
        )
        self.admin = User.objects.create_user(
            email='reviewer@test.com', password='pw', is_staff=True, is_content_admin=True,
        )
        InstitutionMembership.objects.create(
            institution=self.institution, user=self.teacher, role='teacher',
        )
        self.source = Pregunta.objects.create(
            area=self.area,
            enunciado='¿Qué proceso realizan los cloroplastos?',
            tipo='seleccion_unica',
            dificultad='media',
            competencia='interpretar',
            explicacion='Realizan la fotosíntesis.',
            scope='institutional',
            origin='teacher',
            institution=self.institution,
            created_by=self.teacher,
            institutional_status='published',
            eligibility_status='pending',
            active=True,
        )
        for index, text in enumerate(['Fotosíntesis', 'Respiración', 'Digestión', 'Fermentación']):
            OpcionRespuesta.objects.create(
                pregunta=self.source,
                texto=text,
                es_correcta=index == 0,
                orden=index,
            )
        self.client.force_authenticate(self.admin)

    def evaluate_source(self):
        return self.client.post(
            f'/api/tutor/preguntas/institutional/{self.source.pk}/evaluar/',
            {
                'decision': 'approved',
                'resultado_determinista': 'approved',
                'resultado_pedagogico': 'approved',
                'resultado_curricular': 'approved',
                'razones': ['Revisión humana registrada.'],
                'incertidumbres': [],
            },
            format='json',
        )

    def test_institutional_source_is_promoted_after_current_human_approval(self):
        evaluation = self.evaluate_source()
        self.assertEqual(evaluation.status_code, 201, evaluation.data)
        self.assertEqual(evaluation.data['eligibility_status'], 'eligible')
        self.assertFalse(Pregunta.objects.filter(scope='general', enunciado=self.source.enunciado).exists())

        response = self.client.post(
            f'/api/tutor/preguntas-institucionales/{self.source.pk}/promocionar/',
        )

        self.assertEqual(response.status_code, 201, response.data)
        official = Pregunta.objects.get(pk=response.data['pregunta_oficial_id'])
        self.assertEqual(official.scope, 'general')
        self.assertTrue(official.active)
        self.assertEqual(official.eligibility_status, 'eligible')
        incorporation = IncorporacionPreguntaIA.objects.get(pregunta_origen=self.source)
        self.assertEqual(incorporation.pregunta, official)
        self.assertEqual(self.source.scope, 'institutional')
        self.assertEqual(self.source.institution, self.institution)

    def test_edit_after_evaluation_invalidates_eligibility_and_blocks_promotion(self):
        evaluation = self.evaluate_source()
        self.assertEqual(evaluation.status_code, 201, evaluation.data)
        self.source.refresh_from_db()
        self.assertEqual(self.source.eligibility_status, 'eligible')

        self.source.enunciado = '¿Qué proceso convierten los cloroplastos en alimento?'
        self.source.save(update_fields=['enunciado'])
        self.source.refresh_from_db()
        self.assertEqual(self.source.eligibility_status, 'pending')

        response = self.client.post(
            f'/api/tutor/preguntas-institucionales/{self.source.pk}/promocionar/',
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['code'], 'QUESTION_NOT_ELIGIBLE')
        self.assertFalse(Pregunta.objects.filter(scope='general', enunciado=self.source.enunciado).exists())
        self.assertFalse(IncorporacionPreguntaIA.objects.filter(pregunta_origen=self.source).exists())

    def test_queryset_content_update_invalidates_evaluation_eligibility(self):
        evaluation = self.evaluate_source()
        self.assertEqual(evaluation.status_code, 201, evaluation.data)
        self.source.refresh_from_db()
        self.assertEqual(self.source.evaluation_status, 'approved')
        original_digest = self.source.evaluaciones.get().content_digest

        Pregunta.objects.filter(pk=self.source.pk).update(enunciado='Enunciado modificado por queryset')
        self.source.refresh_from_db()

        self.assertEqual(self.source.eligibility_status, 'pending')
        self.assertEqual(self.source.evaluaciones.get().content_digest, original_digest)
        response = self.client.post(
            f'/api/tutor/preguntas-institucionales/{self.source.pk}/promocionar/',
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['code'], 'QUESTION_NOT_ELIGIBLE')

    def test_shared_context_edit_invalidates_question_eligibility(self):
        context = Contexto.objects.create(
            area=self.area,
            tipo='texto',
            titulo='Lectura',
            contenido='Texto original del contexto.',
        )
        self.source.contexto = context
        self.source.save(update_fields=['contexto'])
        evaluation = self.evaluate_source()
        self.assertEqual(evaluation.status_code, 201, evaluation.data)
        self.source.refresh_from_db()
        self.assertEqual(self.source.eligibility_status, 'eligible')

        context.contenido = 'Texto modificado del contexto.'
        context.save(update_fields=['contenido'])
        self.source.refresh_from_db()

        self.assertEqual(self.source.eligibility_status, 'pending')
        self.assertEqual(self.source.evaluation_status, 'stale')

    def test_bulk_option_edit_invalidates_eligibility_and_blocks_promotion(self):
        evaluation = self.evaluate_source()
        self.assertEqual(evaluation.status_code, 201, evaluation.data)
        self.source.refresh_from_db()
        original_digest = self.source.evaluaciones.get().content_digest
        correct_option = self.source.opciones.get(es_correcta=True)

        OpcionRespuesta.objects.filter(pk=correct_option.pk).update(es_correcta=False)
        self.source.refresh_from_db()

        self.assertEqual(self.source.eligibility_status, 'pending')
        self.assertEqual(self.source.evaluaciones.get().content_digest, original_digest)
        response = self.client.post(
            f'/api/tutor/preguntas-institucionales/{self.source.pk}/promocionar/',
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['code'], 'QUESTION_NOT_ELIGIBLE')
        self.assertFalse(IncorporacionPreguntaIA.objects.filter(pregunta_origen=self.source).exists())

    def test_approval_request_with_uncertainty_is_recorded_as_review(self):
        response = self.client.post(
            f'/api/tutor/preguntas/institutional/{self.source.pk}/evaluar/',
            {
                'decision': 'approved',
                'resultado_determinista': 'approved',
                'resultado_pedagogico': 'approved',
                'resultado_curricular': 'approved',
                'razones': ['Revisada por contenido editorial.'],
                'incertidumbres': ['No se pudo corroborar la respuesta.'],
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['decision'], 'review')
        self.assertEqual(response.data['eligibility_status'], 'review')

    def test_evaluation_without_rationale_is_not_persisted(self):
        response = self.client.post(
            f'/api/tutor/preguntas/institutional/{self.source.pk}/evaluar/',
            {
                'decision': 'approved',
                'resultado_determinista': 'approved',
                'resultado_pedagogico': 'approved',
                'resultado_curricular': 'approved',
                'razones': [],
                'incertidumbres': [],
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.source.evaluaciones.count(), 0)
        self.source.refresh_from_db()
        self.assertEqual(self.source.eligibility_status, 'pending')
        self.assertEqual(self.source.evaluation_status, 'not_evaluated')

    def test_bulk_ai_option_edit_invalidates_review_and_blocks_promotion(self):
        ai_source = PreguntaIA.objects.create(
            usuario=self.teacher,
            debilidad_objetivo='Fotosíntesis',
            area=self.area,
            enunciado='¿Qué proceso realizan los cloroplastos?',
            dificultad='media',
            explicacion='Realizan la fotosíntesis.',
        )
        for index, text in enumerate(['Fotosíntesis', 'Respiración', 'Digestión', 'Fermentación']):
            OpcionRespuestaIA.objects.create(
                pregunta_ia=ai_source,
                texto=text,
                es_correcta=index == 0,
            )
        evaluation = self.client.post(
            f'/api/tutor/preguntas/ai/{ai_source.pk}/evaluar/',
            {
                'decision': 'approved',
                'resultado_determinista': 'approved',
                'resultado_pedagogico': 'approved',
                'resultado_curricular': 'approved',
                'razones': ['Revisada por contenido editorial.'],
                'incertidumbres': [],
            },
            format='json',
        )
        self.assertEqual(evaluation.status_code, 201, evaluation.data)
        original_digest = ai_source.evaluaciones.get().content_digest
        correct_option = ai_source.opciones.get(es_correcta=True)

        OpcionRespuestaIA.objects.filter(pk=correct_option.pk).update(es_correcta=False)
        ai_source.refresh_from_db()

        self.assertEqual(ai_source.eligibility_status, 'pending')
        self.assertEqual(ai_source.evaluaciones.get().content_digest, original_digest)
        response = self.client.post(f'/api/tutor/preguntas-ia/{ai_source.pk}/promocionar/')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['code'], 'QUESTION_NOT_ELIGIBLE')
        self.assertFalse(IncorporacionPreguntaIA.objects.filter(pregunta_ia=ai_source).exists())

    def test_institution_teacher_cannot_review_or_promote_to_general_bank(self):
        self.client.force_authenticate(self.teacher)
        review = self.client.post(
            f'/api/tutor/preguntas/institutional/{self.source.pk}/evaluar/',
            {'decision': 'approved', 'razones': ['Prueba'], 'incertidumbres': []},
            format='json',
        )
        promotion = self.client.post(
            f'/api/tutor/preguntas-institucionales/{self.source.pk}/promocionar/',
        )

        self.assertEqual(review.status_code, 403)
        self.assertEqual(promotion.status_code, 403)
        self.assertEqual(self.source.evaluaciones.count(), 0)
        self.assertEqual(IncorporacionPreguntaIA.objects.count(), 0)

    def test_imported_general_candidate_requires_review_before_activation(self):
        imported = Pregunta.objects.create(
            area=self.area,
            enunciado='¿Qué proceso realizan los cloroplastos?',
            tipo='seleccion_unica',
            dificultad='media',
            competencia='interpretar',
            explicacion='Realizan la fotosíntesis.',
            scope='general',
            origin='official_import',
            active=False,
            eligibility_status='pending',
        )
        for index, text in enumerate(['Fotosíntesis', 'Respiración', 'Digestión', 'Fermentación']):
            OpcionRespuesta.objects.create(
                pregunta=imported,
                texto=text,
                es_correcta=index == 0,
                orden=index,
            )

        evaluation = self.client.post(
            f'/api/tutor/preguntas/imported/{imported.pk}/evaluar/',
            {
                'decision': 'approved',
                'resultado_determinista': 'approved',
                'resultado_pedagogico': 'approved',
                'resultado_curricular': 'approved',
                'razones': ['Fuente oficial revisada.'],
                'incertidumbres': [],
            },
            format='json',
        )
        self.assertEqual(evaluation.status_code, 201, evaluation.data)

        promotion = self.client.post(
            f'/api/tutor/preguntas-importadas/{imported.pk}/promocionar/',
        )

        self.assertEqual(promotion.status_code, 201, promotion.data)
        target = Pregunta.objects.get(pk=promotion.data['pregunta_oficial_id'])
        self.assertTrue(target.active)
        self.assertEqual(target.pk, imported.pk)
        self.assertEqual(target.origin, 'official_import')
        self.assertEqual(IncorporacionPreguntaIA.objects.get(pregunta_origen=imported).pregunta, target)
        imported.refresh_from_db()
        self.assertTrue(imported.active)

    def test_failed_incorporation_rolls_back_official_question_and_options(self):
        evaluation = self.evaluate_source()
        self.assertEqual(evaluation.status_code, 201, evaluation.data)
        self.client.raise_request_exception = False

        with patch(
            'apps.preguntas.models.IncorporacionPreguntaIA.objects.create',
            side_effect=DatabaseError('simulated incorporation write failure'),
        ):
            response = self.client.post(
                f'/api/tutor/preguntas-institucionales/{self.source.pk}/promocionar/',
            )

        self.assertEqual(response.status_code, 500)
        self.assertFalse(Pregunta.objects.filter(scope='general', enunciado=self.source.enunciado).exists())
        self.assertFalse(IncorporacionPreguntaIA.objects.filter(pregunta_origen=self.source).exists())

    def test_exact_general_duplicate_forces_rejection_and_blocks_promotion(self):
        existing = Pregunta.objects.create(
            area=self.area,
            enunciado=self.source.enunciado,
            dificultad=self.source.dificultad,
            explicacion=self.source.explicacion,
            scope='general',
            origin='official_import',
        )
        for option in self.source.opciones.all():
            OpcionRespuesta.objects.create(
                pregunta=existing,
                texto=option.texto,
                es_correcta=option.es_correcta,
                orden=option.orden,
            )
        response = self.evaluate_source()

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['decision'], 'rejected')
        self.source.refresh_from_db()
        self.assertEqual(self.source.eligibility_status, 'rejected')

        promotion = self.client.post(
            f'/api/tutor/preguntas-institucionales/{self.source.pk}/promocionar/',
        )

        self.assertEqual(promotion.status_code, 409)
        self.assertFalse(IncorporacionPreguntaIA.objects.filter(pregunta_origen=self.source).exists())
