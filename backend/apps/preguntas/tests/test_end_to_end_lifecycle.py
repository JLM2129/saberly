from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework import status
from django.test import TestCase

from apps.preguntas.models import (
    Area, IncorporacionPreguntaIA, OpcionRespuesta, OpcionRespuestaIA, Pregunta, PreguntaIA, SubArea,
)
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
OPCIONES = ['Fotosíntesis', 'Respiración', 'Digestión', 'Fermentación']


class EndToEndLifecycleBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(email='admin@test.com', password='pw', is_staff=True, is_content_admin=True)
        cls.area = Area.objects.create(nombre='Biología')
        cls.subarea = SubArea.objects.create(area=cls.area, nombre='Célula')

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def add_options(self, pregunta):
        for index, texto in enumerate(OPCIONES):
            OpcionRespuesta.objects.create(
                pregunta=pregunta, texto=texto, es_correcta=index == 0, orden=index,
            )


class EndToEndPreguntaIALifecycleTest(EndToEndLifecycleBase):
    def test_pregunta_ia_complete_lifecycle(self):
        student = User.objects.create_user(email='student@test.com', password='pw')
        source = PreguntaIA.objects.create(
            usuario=student,
            debilidad_objetivo='Fotosíntesis',
            area=self.area,
            enunciado='¿Qué proceso realizan los cloroplastos?',
            explicacion='Realizan la fotosíntesis.',
        )
        for index, texto in enumerate(OPCIONES):
            OpcionRespuestaIA.objects.create(
                pregunta_ia=source, texto=texto, es_correcta=index == 0,
            )
        self.assertEqual(source.estado_validacion, 'pendiente')
        self.assertFalse(source.promocionada)

        evaluation = self.client.post(
            f'/api/tutor/preguntas/ai/{source.pk}/evaluar/', HUMAN_APPROVAL, format='json',
        )
        self.assertEqual(evaluation.status_code, status.HTTP_201_CREATED, evaluation.data)
        self.assertEqual(evaluation.data['eligibility_status'], 'eligible')

        promotion = self.client.post(f'/api/tutor/preguntas-ia/{source.pk}/promocionar/')
        self.assertEqual(promotion.status_code, status.HTTP_201_CREATED, promotion.data)

        official = Pregunta.objects.get(pk=promotion.data['pregunta_oficial_id'])
        self.assertEqual(official.scope, 'general')
        self.assertTrue(official.active)
        self.assertEqual(official.origin, 'ai')
        self.assertEqual(official.opciones.count(), 4)

        source.refresh_from_db()
        self.assertTrue(source.promocionada)
        self.assertEqual(source.estado_validacion, 'aprobada')
        self.assertTrue(
            IncorporacionPreguntaIA.objects.filter(pregunta_ia=source, pregunta=official).exists()
        )


class EndToEndPreguntaInstitucionalLifecycleTest(EndToEndLifecycleBase):
    def test_pregunta_institucional_complete_lifecycle(self):
        institution = Institution.objects.create(name='Colegio Test')
        teacher = User.objects.create_user(email='teacher@test.com', password='pw', is_teacher=True)
        InstitutionMembership.objects.create(institution=institution, user=teacher, role='teacher')
        source = Pregunta.objects.create(
            area=self.area,
            subarea=self.subarea,
            enunciado='¿Qué proceso realizan los cloroplastos?',
            tipo='seleccion_unica',
            dificultad='media',
            competencia='interpretar',
            explicacion='Realizan la fotosíntesis.',
            scope='institutional',
            origin='teacher',
            institution=institution,
            created_by=teacher,
            institutional_status='published',
            eligibility_status='pending',
            active=True,
        )
        self.add_options(source)

        evaluation = self.client.post(
            f'/api/tutor/preguntas/institutional/{source.pk}/evaluar/', HUMAN_APPROVAL, format='json',
        )
        self.assertEqual(evaluation.status_code, status.HTTP_201_CREATED, evaluation.data)

        promotion = self.client.post(f'/api/tutor/preguntas-institucionales/{source.pk}/promocionar/')
        self.assertEqual(promotion.status_code, status.HTTP_201_CREATED, promotion.data)

        official = Pregunta.objects.get(pk=promotion.data['pregunta_oficial_id'])
        self.assertEqual(official.scope, 'general')
        self.assertTrue(official.active)
        self.assertEqual(official.eligibility_status, 'eligible')
        self.assertEqual(IncorporacionPreguntaIA.objects.get(pregunta_origen=source).pregunta, official)


class EndToEndPreguntaImportadaLifecycleTest(EndToEndLifecycleBase):
    def test_pregunta_importada_complete_lifecycle(self):
        imported = Pregunta.objects.create(
            area=self.area,
            subarea=self.subarea,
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
        self.add_options(imported)

        evaluation = self.client.post(
            f'/api/tutor/preguntas/imported/{imported.pk}/evaluar/', HUMAN_APPROVAL, format='json',
        )
        self.assertEqual(evaluation.status_code, status.HTTP_201_CREATED, evaluation.data)

        promotion = self.client.post(f'/api/tutor/preguntas-importadas/{imported.pk}/promocionar/')
        self.assertEqual(promotion.status_code, status.HTTP_201_CREATED, promotion.data)

        imported.refresh_from_db()
        self.assertTrue(imported.active)
        self.assertEqual(imported.eligibility_status, 'eligible')
        self.assertEqual(IncorporacionPreguntaIA.objects.get(pregunta_origen=imported).pregunta, imported)

        second = self.client.post(f'/api/tutor/preguntas-importadas/{imported.pk}/promocionar/')
        self.assertEqual(second.status_code, status.HTTP_400_BAD_REQUEST)


class EndToEndIntegrityTest(EndToEndLifecycleBase):
    def create_ai_source(self):
        student = User.objects.create_user(email='ia-student@test.com', password='pw')
        source = PreguntaIA.objects.create(
            usuario=student,
            debilidad_objetivo='Fotosíntesis',
            area=self.area,
            enunciado='¿Qué proceso realizan los cloroplastos?',
            explicacion='Realizan la fotosíntesis.',
        )
        for index, texto in enumerate(OPCIONES):
            OpcionRespuestaIA.objects.create(pregunta_ia=source, texto=texto, es_correcta=index == 0)
        return source

    def test_pending_source_without_evaluation_cannot_be_promoted(self):
        source = self.create_ai_source()
        before = Pregunta.objects.count()

        promotion = self.client.post(f'/api/tutor/preguntas-ia/{source.pk}/promocionar/')

        self.assertEqual(promotion.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(promotion.data['code'], 'QUESTION_NOT_ELIGIBLE')
        self.assertEqual(Pregunta.objects.count(), before)
        source.refresh_from_db()
        self.assertFalse(source.promocionada)

    def test_rejected_evaluation_blocks_promotion(self):
        source = self.create_ai_source()
        rejected = {
            **HUMAN_APPROVAL,
            'decision': 'rejected',
            'resultado_determinista': 'rejected',
            'resultado_pedagogico': 'rejected',
            'resultado_curricular': 'rejected',
        }
        evaluation = self.client.post(
            f'/api/tutor/preguntas/ai/{source.pk}/evaluar/', rejected, format='json',
        )
        self.assertEqual(evaluation.status_code, status.HTTP_201_CREATED, evaluation.data)
        self.assertNotEqual(evaluation.data['eligibility_status'], 'eligible')
        before = Pregunta.objects.count()

        promotion = self.client.post(f'/api/tutor/preguntas-ia/{source.pk}/promocionar/')

        self.assertEqual(promotion.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(promotion.data['code'], 'QUESTION_NOT_ELIGIBLE')
        self.assertEqual(Pregunta.objects.count(), before)
        source.refresh_from_db()
        self.assertFalse(source.promocionada)

    def test_edit_after_approval_makes_evaluation_obsolete(self):
        source = self.create_ai_source()
        evaluation = self.client.post(
            f'/api/tutor/preguntas/ai/{source.pk}/evaluar/', HUMAN_APPROVAL, format='json',
        )
        self.assertEqual(evaluation.status_code, status.HTTP_201_CREATED, evaluation.data)

        source.enunciado = '¿Qué organelo realiza la fotosíntesis en la célula vegetal?'
        source.save()
        promotion = self.client.post(f'/api/tutor/preguntas-ia/{source.pk}/promocionar/')

        self.assertEqual(promotion.status_code, status.HTTP_409_CONFLICT, promotion.data)
        self.assertEqual(promotion.data['code'], 'QUESTION_NOT_ELIGIBLE')


class StudentOfficialBankVisibilityTest(EndToEndLifecycleBase):
    @staticmethod
    def question_ids(response):
        return {item['id'] for item in response.data}

    def create_question(self, enunciado, **overrides):
        values = {
            'area': self.area,
            'subarea': self.subarea,
            'enunciado': enunciado,
            'tipo': 'seleccion_unica',
            'dificultad': 'media',
            'competencia': 'interpretar',
            'explicacion': 'Explicación.',
            'scope': 'general',
            'origin': 'other',
            'eligibility_status': 'eligible',
            'active': True,
        }
        values.update(overrides)
        pregunta = Pregunta.objects.create(**values)
        self.add_options(pregunta)
        return pregunta

    def student_client(self, email, institution=None):
        user = User.objects.create_user(email=email, password='pw')
        if institution is not None:
            InstitutionMembership.objects.create(institution=institution, user=user, role='student')
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_student_sees_only_active_official_questions_they_can_access(self):
        institution_a = Institution.objects.create(name='Colegio A')
        institution_b = Institution.objects.create(name='Colegio B')
        teacher = User.objects.create_user(email='docente-a@test.com', password='pw', is_teacher=True)
        general = self.create_question('General activa')
        private_a = self.create_question(
            'Institucional de A', scope='institutional', origin='teacher', institution=institution_a,
            created_by=teacher, institutional_status='published',
        )
        inactive = self.create_question('General inactiva', active=False)
        pending = self.create_question('General pendiente', eligibility_status='pending', active=False)
        rejected = self.create_question('General rechazada', eligibility_status='not_eligible', active=False)

        member_a = self.student_client('alumno-a@test.com', institution_a)
        member_b = self.student_client('alumno-b@test.com', institution_b)
        no_institution = self.student_client('sin-institucion@test.com')

        for client in (member_a, no_institution):
            ids = self.question_ids(client.get('/api/preguntas/banco/'))
            self.assertIn(general.pk, ids)
            self.assertNotIn(inactive.pk, ids)
            self.assertNotIn(pending.pk, ids)
            self.assertNotIn(rejected.pk, ids)
        self.assertIn(private_a.pk, self.question_ids(member_a.get('/api/preguntas/banco/')))
        self.assertNotIn(private_a.pk, self.question_ids(no_institution.get('/api/preguntas/banco/')))

        ids_b = self.question_ids(member_b.get('/api/preguntas/banco/'))
        self.assertIn(general.pk, ids_b)
        self.assertNotIn(private_a.pk, ids_b)

    def test_deactivated_user_token_is_rejected(self):
        from rest_framework_simplejwt.tokens import RefreshToken

        user = User.objects.create_user(email='inactivo@test.com', password='pw')
        self.create_question('General')
        token = str(RefreshToken.for_user(user).access_token)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertEqual(client.get('/api/preguntas/banco/').status_code, status.HTTP_200_OK)

        user.is_active = False
        user.save(update_fields=['is_active'])

        self.assertEqual(client.get('/api/preguntas/banco/').status_code, status.HTTP_401_UNAUTHORIZED)

    def test_anonymous_user_sees_only_general_questions(self):
        institution = Institution.objects.create(name='Colegio C')
        teacher = User.objects.create_user(email='docente-c@test.com', password='pw', is_teacher=True)
        general = self.create_question('General')
        private = self.create_question(
            'Institucional', scope='institutional', origin='teacher', institution=institution,
            created_by=teacher, institutional_status='published',
        )

        ids = self.question_ids(APIClient().get('/api/preguntas/banco/'))

        self.assertIn(general.pk, ids)
        self.assertNotIn(private.pk, ids)
