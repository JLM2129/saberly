import threading
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from rest_framework import status
from rest_framework.test import APIClient

from apps.preguntas.models import Area, IncorporacionPreguntaIA, OpcionRespuesta, Pregunta, RegistroAuditoriaPregunta
from apps.users.models import Institution, InstitutionMembership

User = get_user_model()

HUMAN_APPROVAL = {
    'decision': 'approved',
    'resultado_determinista': 'approved',
    'resultado_pedagogico': 'approved',
    'resultado_curricular': 'approved',
    'razones': ['Revisión humana registrada.'],
    'incertidumbres': [],
}


class OfficialBankExposureTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = Area.objects.create(nombre='Ciencias')
        cls.student = User.objects.create_user(email='student@test.com', password='pw')

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.student)

    def make_general(self, text, **kwargs):
        defaults = {'area': self.area, 'enunciado': text, 'eligibility_status': 'eligible', 'active': True}
        defaults.update(kwargs)
        return Pregunta.objects.create(**defaults)

    def visible_ids(self):
        response = self.client.get('/api/preguntas/banco/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return {item['id'] for item in response.data}

    def test_eligible_active_general_question_stays_visible(self):
        visible = self.make_general('Elegible activa')
        self.assertIn(visible.pk, self.visible_ids())

    def test_general_questions_not_eligible_are_hidden(self):
        hidden = [
            self.make_general('Pendiente', eligibility_status='pending'),
            self.make_general('En revisión', eligibility_status='review'),
            self.make_general('Rechazada', eligibility_status='rejected'),
        ]
        ids = self.visible_ids()
        for question in hidden:
            self.assertNotIn(question.pk, ids)

    def test_inactive_eligible_general_question_is_hidden(self):
        inactive = self.make_general('Elegible inactiva', active=False)
        self.assertNotIn(inactive.pk, self.visible_ids())

    def test_imported_candidate_not_promoted_is_hidden(self):
        candidate = Pregunta.objects.create(
            area=self.area,
            enunciado='Importada sin promover',
            scope='general',
            origin='import',
            active=False,
            eligibility_status='pending',
        )
        self.assertNotIn(candidate.pk, self.visible_ids())

    def test_other_school_private_institutional_question_is_hidden(self):
        school_b = Institution.objects.create(name='Colegio B')
        private = Pregunta.objects.create(
            area=self.area,
            enunciado='Privada de otro colegio',
            scope='institutional',
            origin='teacher',
            institution=school_b,
            institutional_status='draft',
            active=True,
        )
        self.assertNotIn(private.pk, self.visible_ids())


class CrossInstitutionIsolationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = Area.objects.create(nombre='Biología')
        cls.school_a = Institution.objects.create(name='Colegio A')
        cls.school_b = Institution.objects.create(name='Colegio B')
        cls.teacher_a = User.objects.create_user(email='ta@test.com', password='pw', is_teacher=True)
        cls.teacher_b = User.objects.create_user(email='tb@test.com', password='pw', is_teacher=True)
        cls.admin = User.objects.create_user(email='admin@test.com', password='pw', is_staff=True, is_content_admin=True)
        InstitutionMembership.objects.create(institution=cls.school_a, user=cls.teacher_a, role='teacher')
        InstitutionMembership.objects.create(institution=cls.school_b, user=cls.teacher_b, role='teacher')

    def setUp(self):
        self.client = APIClient()
        self.question_b = Pregunta.objects.create(
            area=self.area,
            enunciado='Pregunta del colegio B',
            scope='institutional',
            origin='teacher',
            institution=self.school_b,
            created_by=self.teacher_b,
            institutional_status='published',
            eligibility_status='pending',
            active=True,
            tipo='seleccion_unica',
            dificultad='media',
            competencia='interpretar',
            explicacion='Realizan la fotosíntesis.',
        )
        for index, texto in enumerate(['Fotosíntesis', 'Respiración', 'Digestión', 'Fermentación']):
            OpcionRespuesta.objects.create(pregunta=self.question_b, texto=texto, es_correcta=index == 0, orden=index)
        self.original_enunciado = self.question_b.enunciado

    def test_teacher_cannot_read_other_school_question(self):
        self.client.force_authenticate(self.teacher_a)
        response = self.client.get(f'/api/preguntas/teacher/{self.question_b.pk}/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_teacher_cannot_edit_other_school_question(self):
        self.client.force_authenticate(self.teacher_a)
        response = self.client.patch(
            f'/api/preguntas/teacher/{self.question_b.pk}/', {'enunciado': 'Cambiada'}, format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.question_b.refresh_from_db()
        self.assertEqual(self.question_b.enunciado, self.original_enunciado)

    def test_teacher_cannot_evaluate_other_school_question(self):
        self.client.force_authenticate(self.teacher_a)
        response = self.client.post(
            f'/api/tutor/preguntas/institutional/{self.question_b.pk}/evaluar/', HUMAN_APPROVAL, format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(self.question_b.evaluaciones.exists())

    def test_teacher_cannot_promote_other_school_question(self):
        self.client.force_authenticate(self.teacher_a)
        response = self.client.post(f'/api/tutor/preguntas-institucionales/{self.question_b.pk}/promocionar/')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(Pregunta.objects.filter(scope='general', enunciado=self.question_b.enunciado).exists())

    def test_teacher_with_nonexistent_id_gets_404_not_500(self):
        self.client.force_authenticate(self.teacher_a)
        response = self.client.get('/api/preguntas/teacher/999999/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_admin_can_evaluate_same_question_as_control(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            f'/api/tutor/preguntas/institutional/{self.question_b.pk}/evaluar/', HUMAN_APPROVAL, format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)


def make_promotable_institutional_question(test, admin):
    school = Institution.objects.create(name='Colegio Promo')
    teacher = User.objects.create_user(email=f'teacher-{school.pk}@test.com', password='pw', is_teacher=True)
    InstitutionMembership.objects.create(institution=school, user=teacher, role='teacher')
    area = Area.objects.create(nombre=f'Área {school.pk}')
    source = Pregunta.objects.create(
        area=area,
        enunciado='¿Qué proceso realizan los cloroplastos?',
        tipo='seleccion_unica',
        dificultad='media',
        competencia='interpretar',
        explicacion='Realizan la fotosíntesis.',
        scope='institutional',
        origin='teacher',
        institution=school,
        created_by=teacher,
        institutional_status='published',
        eligibility_status='pending',
        active=True,
    )
    for index, texto in enumerate(['Fotosíntesis', 'Respiración', 'Digestión', 'Fermentación']):
        OpcionRespuesta.objects.create(pregunta=source, texto=texto, es_correcta=index == 0, orden=index)
    client = APIClient()
    client.force_authenticate(admin)
    evaluation = client.post(
        f'/api/tutor/preguntas/institutional/{source.pk}/evaluar/', HUMAN_APPROVAL, format='json',
    )
    test.assertEqual(evaluation.status_code, status.HTTP_201_CREATED, evaluation.data)
    return source


class PromotionRollbackTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(email='admin-rb@test.com', password='pw', is_staff=True, is_content_admin=True)
        self.source = make_promotable_institutional_question(self, self.admin)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def test_failed_link_creation_leaves_no_partial_official_question(self):
        general_before = Pregunta.objects.filter(scope='general').count()
        options_before = OpcionRespuesta.objects.count()

        with patch.object(IncorporacionPreguntaIA.objects, 'create', side_effect=IntegrityError('simulado')):
            response = self.client.post(f'/api/tutor/preguntas-institucionales/{self.source.pk}/promocionar/')

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn('PROMOTION_CONFLICT', str(response.data))
        self.assertEqual(Pregunta.objects.filter(scope='general').count(), general_before)
        self.assertEqual(OpcionRespuesta.objects.count(), options_before)
        self.assertFalse(IncorporacionPreguntaIA.objects.exists())
        self.source.refresh_from_db()
        self.assertEqual(self.source.eligibility_status, 'eligible')


@skipUnless(connection.vendor == 'postgresql', 'La concurrencia real requiere PostgreSQL.')
class PromotionConcurrencyPostgresTests(TransactionTestCase):
    def test_two_simultaneous_promotions_create_exactly_one_official_question(self):
        admin = User.objects.create_user(email='admin-cc@test.com', password='pw', is_staff=True, is_content_admin=True)
        source = make_promotable_institutional_question(self, admin)
        barrier = threading.Barrier(2)
        results = []

        def promote():
            try:
                client = APIClient()
                client.force_authenticate(admin)
                barrier.wait(timeout=30)
                response = client.post(f'/api/tutor/preguntas-institucionales/{source.pk}/promocionar/')
                results.append((response.status_code, str(response.data)))
            except Exception as exc:  # noqa: BLE001 - se registra para aserción posterior
                results.append(('exception', repr(exc)))
            finally:
                connection.close()

        threads = [threading.Thread(target=promote) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)

        self.assertEqual(len(results), 2, results)
        codes = sorted(code for code, _ in results)
        self.assertEqual(codes.count(201), 1, results)
        self.assertTrue(all(code in (201, 400, 409) for code in codes), results)
        self.assertEqual(
            Pregunta.objects.filter(scope='general', enunciado=source.enunciado).count(), 1,
        )
        self.assertEqual(IncorporacionPreguntaIA.objects.filter(pregunta_origen=source).count(), 1)


@skipUnless(connection.vendor == 'postgresql', 'El bloqueo FOR UPDATE solo se verifica en PostgreSQL.')
class PromotionRowLockPostgresTests(TestCase):
    def test_promotion_locks_source_row_before_checking_state(self):
        admin = User.objects.create_user(email='admin-lock@test.com', password='pw', is_staff=True, is_content_admin=True)
        source = make_promotable_institutional_question(self, admin)
        client = APIClient()
        client.force_authenticate(admin)

        with CaptureQueriesContext(connection) as context:
            response = client.post(f'/api/tutor/preguntas-institucionales/{source.pk}/promocionar/')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        table = Pregunta._meta.db_table
        lock_queries = [
            query['sql'] for query in context.captured_queries
            if 'FOR UPDATE' in query['sql'] and f'"{table}"' in query['sql']
        ]
        self.assertTrue(lock_queries, 'La promoción debe bloquear la fila de origen con SELECT ... FOR UPDATE.')


class SharedOutsideInstitutionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(email='admin-share@test.com', password='pw', is_staff=True, is_content_admin=True)
        cls.school_a = Institution.objects.create(name='Colegio Compartir A')
        cls.teacher_a = User.objects.create_user(email='ta-share@test.com', password='pw', is_teacher=True)
        InstitutionMembership.objects.create(institution=cls.school_a, user=cls.teacher_a, role='teacher')
        cls.school_b = Institution.objects.create(name='Colegio Compartir B')
        cls.teacher_b = User.objects.create_user(email='tb-share@test.com', password='pw', is_teacher=True)
        InstitutionMembership.objects.create(institution=cls.school_b, user=cls.teacher_b, role='teacher')
        cls.student_b = User.objects.create_user(email='sb-share@test.com', password='pw')
        InstitutionMembership.objects.create(institution=cls.school_b, user=cls.student_b, role='student')

    def setUp(self):
        self.question = make_promotable_institutional_question(self, self.admin)
        self.question.refresh_from_db()
        self.owner = APIClient()
        self.owner.force_authenticate(self.question.created_by)
        self.outsider_teacher = APIClient()
        self.outsider_teacher.force_authenticate(self.teacher_b)
        self.outsider_student = APIClient()
        self.outsider_student.force_authenticate(self.student_b)
        self.anonymous = APIClient()

    def share(self, client, value, pk=None):
        return client.post(
            f'/api/preguntas/teacher/{pk or self.question.pk}/compartir/',
            {'shared_outside_institution': value},
            format='json',
        )

    def bank_ids(self, client):
        response = client.get('/api/preguntas/banco/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return {item['id'] for item in response.data}

    def test_question_is_private_by_default(self):
        self.question.refresh_from_db()
        self.assertFalse(self.question.shared_outside_institution)
        self.assertNotIn(self.question.pk, self.bank_ids(self.outsider_student))

    def test_owner_can_share_eligible_question_and_outsider_student_sees_it(self):
        response = self.share(self.owner, True)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertIn(self.question.pk, self.bank_ids(self.outsider_student))

    def test_shared_question_is_not_exposed_to_anonymous_users(self):
        self.share(self.owner, True)
        response = self.anonymous.get('/api/preguntas/banco/')
        self.assertNotIn(self.question.pk, {item['id'] for item in response.data})

    def test_withdrawing_share_removes_visibility_without_deleting_question(self):
        self.share(self.owner, True)
        response = self.share(self.owner, False)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn(self.question.pk, self.bank_ids(self.outsider_student))
        self.question.refresh_from_db()
        self.assertTrue(self.question.active)
        self.assertIsNotNone(self.question.institution_id)

    def test_sharing_writes_audit_record_with_actor(self):
        self.share(self.owner, True)
        record = RegistroAuditoriaPregunta.objects.get(pregunta=self.question)
        self.assertEqual(record.accion, RegistroAuditoriaPregunta.ACCION_COMPARTIR)
        self.assertEqual(record.actor_id, self.question.created_by_id)
        self.assertTrue(record.detalle['nuevo'])
        self.assertFalse(record.detalle['anterior'])

    def test_rejected_share_writes_no_audit_record(self):
        self.share(self.outsider_teacher, True)
        self.share(self.owner, 'si')
        self.assertFalse(RegistroAuditoriaPregunta.objects.filter(pregunta=self.question).exists())

    def test_repeated_share_with_same_value_writes_single_audit_record(self):
        self.share(self.owner, True)
        response = self.share(self.owner, True)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(RegistroAuditoriaPregunta.objects.filter(pregunta=self.question).count(), 1)

    def test_audit_records_cannot_be_modified_or_deleted(self):
        self.share(self.owner, True)
        record = RegistroAuditoriaPregunta.objects.get(pregunta=self.question)
        record.accion = RegistroAuditoriaPregunta.ACCION_RETIRAR_COMPARTIR
        with self.assertRaises(ValidationError):
            record.save()
        with self.assertRaises(ValidationError):
            RegistroAuditoriaPregunta.objects.filter(pk=record.pk).update(accion='promocion')
        with self.assertRaises(ValidationError):
            record.delete()
        self.assertEqual(RegistroAuditoriaPregunta.objects.get(pk=record.pk).accion, 'compartir')

    def test_audit_bulk_and_queryset_mutations_are_blocked(self):
        self.share(self.owner, True)
        record = RegistroAuditoriaPregunta.objects.get(pregunta=self.question)
        with self.assertRaises(ValidationError):
            RegistroAuditoriaPregunta.objects.bulk_update([record], ['accion'])
        with self.assertRaises(ValidationError):
            RegistroAuditoriaPregunta.objects.filter(pk=record.pk).delete()
        self.assertEqual(RegistroAuditoriaPregunta.objects.get(pk=record.pk).accion, 'compartir')

    def test_audit_bulk_create_is_blocked_and_count_is_unchanged(self):
        self.share(self.owner, True)
        record = RegistroAuditoriaPregunta.objects.get(pregunta=self.question)
        total_antes = RegistroAuditoriaPregunta.objects.count()
        with self.assertRaises(ValidationError):
            RegistroAuditoriaPregunta.objects.bulk_create([
                RegistroAuditoriaPregunta(
                    pregunta=self.question, actor=self.question.created_by,
                    accion=RegistroAuditoriaPregunta.ACCION_PROMOCION,
                )
            ])
        self.assertEqual(RegistroAuditoriaPregunta.objects.count(), total_antes)
        self.assertEqual(RegistroAuditoriaPregunta.objects.get(pk=record.pk).accion, 'compartir')

        response = self.share(self.outsider_teacher, False)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.question.refresh_from_db()
        self.assertTrue(self.question.shared_outside_institution)

    def test_content_admin_without_owner_membership_cannot_share(self):
        self.admin.is_content_admin = True
        self.admin.save()
        client = APIClient()
        client.force_authenticate(self.admin)
        response = self.share(client, True)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_cannot_share_question_that_is_not_eligible(self):
        Pregunta.objects.filter(pk=self.question.pk).update(eligibility_status='pending')
        response = self.share(self.owner, True)
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertNotIn(self.question.pk, self.bank_ids(self.outsider_student))

    def test_editing_content_revokes_share_until_reauthorized(self):
        self.share(self.owner, True)
        response = self.owner.patch(
            f'/api/preguntas/teacher/{self.question.pk}/', {'enunciado': 'Enunciado modificado'}, format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.question.refresh_from_db()
        self.assertFalse(self.question.shared_outside_institution)
        self.assertEqual(self.question.eligibility_status, 'pending')
        self.assertNotIn(self.question.pk, self.bank_ids(self.outsider_student))

    def test_share_flag_cannot_be_set_through_teacher_write_api(self):
        response = self.owner.patch(
            f'/api/preguntas/teacher/{self.question.pk}/',
            {'shared_outside_institution': True},
            format='json',
        )
        self.question.refresh_from_db()
        self.assertFalse(self.question.shared_outside_institution)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)


class AdminPrivilegeBoundaryTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(email='admin-bound@test.com', password='pw', is_staff=True, is_content_admin=True)
        self.school = Institution.objects.create(name='Colegio Limites Admin')
        self.teacher = User.objects.create_user(email='teacher-bound@test.com', password='pw', is_teacher=True)
        InstitutionMembership.objects.create(institution=self.school, user=self.teacher, role='teacher')
        self.institution_admin = User.objects.create_user(
            email='instadmin-bound@test.com', password='pw', is_teacher=True,
        )
        InstitutionMembership.objects.create(institution=self.school, user=self.institution_admin, role='admin')
        self.question = make_promotable_institutional_question(self, self.admin)
        self.promote_url = f'/api/tutor/preguntas-institucionales/{self.question.pk}/promocionar/'

    def client_for(self, user=None):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        return client

    def test_profile_update_cannot_grant_admin_flags(self):
        response = self.client_for(self.teacher).patch(
            '/api/users/profile/',
            {'is_staff': True, 'is_superuser': True, 'is_content_admin': True},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.teacher.refresh_from_db()
        self.assertFalse(self.teacher.is_staff)
        self.assertFalse(self.teacher.is_superuser)
        self.assertFalse(self.teacher.is_content_admin)

    def test_teacher_request_parameters_cannot_grant_promotion_rights(self):
        response = self.client_for(self.teacher).post(
            self.promote_url, {'is_staff': True, 'is_content_admin': True}, format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(IncorporacionPreguntaIA.objects.exists())

    def test_institution_admin_membership_does_not_grant_global_promotion(self):
        response = self.client_for(self.institution_admin).post(self.promote_url, format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(IncorporacionPreguntaIA.objects.exists())

    def test_teacher_cannot_evaluate_institutional_source_globally(self):
        response = self.client_for(self.teacher).post(
            f'/api/tutor/preguntas/institutional/{self.question.pk}/evaluar/', {}, format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_anonymous_user_cannot_promote(self):
        response = self.client_for().post(self.promote_url, format='json')
        self.assertIn(response.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))
        self.assertFalse(IncorporacionPreguntaIA.objects.exists())

    def test_is_staff_alone_cannot_assign_contexts(self):
        staff_only = User.objects.create_user(email='staff-only@test.com', password='pw', is_staff=True)
        response = self.client_for(staff_only).post('/api/preguntas/assign-context/', {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn('contextos_creados', response.data)
        self.assertNotIn('preguntas_actualizadas', response.data)

    def test_assign_context_endpoint_does_not_assign_or_create_contexts(self):
        from apps.preguntas.models import Contexto
        self.question.contexto = None
        self.question.save(update_fields=['contexto'])
        Contexto.objects.create(area=self.question.area, tipo='texto', titulo='Existente', contenido='x')
        contextos_antes = Contexto.objects.count()

        response = self.client_for(self.admin).post('/api/preguntas/assign-context/', {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['contextos_creados'], 0)
        self.assertEqual(response.data['preguntas_actualizadas'], 0)
        self.assertEqual(response.data['preguntas_sin_contexto'], 1)
        self.assertEqual(Contexto.objects.count(), contextos_antes)
        self.question.refresh_from_db()
        self.assertIsNone(self.question.contexto_id)

    def test_content_admin_and_superuser_can_assign_contexts(self):
        superuser = User.objects.create_user(
            email='ctx-superuser@test.com', password='pw', is_superuser=True, is_staff=True,
        )
        for user in (self.admin, superuser):
            response = self.client_for(user).post('/api/preguntas/assign-context/', {}, format='json')
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
            self.assertEqual(response.data['status'], 'ok')
            self.assertIn('contextos_creados', response.data)
            self.assertIn('preguntas_actualizadas', response.data)
