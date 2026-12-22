from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework import status

from apps.preguntas.models import Area, Pregunta, OpcionRespuesta, ProgresoDebilidad
from apps.users.models import Institution, InstitutionMembership
from apps.simulacros.models import Simulacro, DetalleSimulacro
from apps.estadisticas.services.analytics_service import (
    calcular_proyeccion_icfes,
    calcular_semaforo_riesgo,
    analizar_fatiga_cognitiva
)

User = get_user_model()


class SuperuserVersusStaffPermissionTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.inst_a = Institution.objects.create(name="Colegio A")
        self.alumno_a = User.objects.create_user(email="alumno.a@test.co", password="Password123!")
        InstitutionMembership.objects.create(institution=self.inst_a, user=self.alumno_a, role='student')
        self.staff_sin_rol = User.objects.create_user(
            email="staff@test.co", password="Password123!", is_staff=True,
        )
        self.superuser = User.objects.create_superuser(email="root@test.co", password="Password123!")

    def test_is_staff_sin_rol_no_accede_a_estadisticas(self):
        self.client.force_authenticate(user=self.staff_sin_rol)
        res = self.client.get('/api/estadisticas/docente/dashboard-general/')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        res = self.client.get(f'/api/estadisticas/docente/estudiantes/{self.alumno_a.id}/')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_superuser_sin_membresia_no_ve_vista_global_de_estudiantes(self):
        self.client.force_authenticate(user=self.superuser)
        res = self.client.get('/api/estadisticas/docente/dashboard-general/')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn('total_estudiantes_registrados', res.data)
        self.assertNotIn('alumno.a@test.co', str(res.data))

    def test_superuser_sin_membresia_no_accede_al_detalle_de_estudiante(self):
        self.client.force_authenticate(user=self.superuser)
        res = self.client.get(f'/api/estadisticas/docente/estudiantes/{self.alumno_a.id}/')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn('alumno.a@test.co', str(res.data))

    def test_superuser_sin_membresia_no_accede_a_listado_debilidades_ni_taller(self):
        self.client.force_authenticate(user=self.superuser)
        for res in (
            self.client.get('/api/estadisticas/docente/estudiantes/'),
            self.client.get('/api/estadisticas/docente/debilidades-grupales/'),
            self.client.post('/api/estadisticas/docente/generar-taller-refuerzo/', {}, format='json'),
        ):
            self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
            self.assertNotIn('alumno.a@test.co', str(res.data))


class AnalyticsAndMultiTenantTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.area_math = Area.objects.create(nombre="Matemáticas", descripcion="Área de Matemáticas")
        self.area_lectura = Area.objects.create(nombre="Lectura Crítica", descripcion="Área de Lectura")

        # Docentes de colegios distintos
        self.docente_colegio_a = User.objects.create_user(
            email="docente.a@sanjose.edu.co",
            password="Password123!",
            first_name="Docente A",
            is_teacher=True,
            school="Colegio San José"
        )
        self.docente_colegio_b = User.objects.create_user(
            email="docente.b@horizonte.edu.co",
            password="Password123!",
            first_name="Docente B",
            is_teacher=True,
            school="Colegio Nuevo Horizonte"
        )

        # Admin global de Saberly
        self.admin_saberly = User.objects.create_user(
            email="admin@saberly.co",
            password="Password123!",
            first_name="Admin Global",
            is_content_admin=True,
            is_staff=True
        )

        # Estudiantes
        self.alumno_a1 = User.objects.create_user(
            email="alumno1@sanjose.edu.co",
            password="Password123!",
            first_name="Alumno A1",
            school="Colegio San José",
            grade="11A"
        )
        self.alumno_b1 = User.objects.create_user(
            email="alumno1@horizonte.edu.co",
            password="Password123!",
            first_name="Alumno B1",
            school="Colegio Nuevo Horizonte",
            grade="11B"
        )

        # La regla de acceso exige membresía compartida además de User.school
        inst_a = Institution.objects.create(name="Colegio San José")
        inst_b = Institution.objects.create(name="Colegio Nuevo Horizonte")
        InstitutionMembership.objects.create(institution=inst_a, user=self.docente_colegio_a, role='teacher')
        InstitutionMembership.objects.create(institution=inst_a, user=self.alumno_a1, role='student')
        InstitutionMembership.objects.create(institution=inst_b, user=self.docente_colegio_b, role='teacher')
        InstitutionMembership.objects.create(institution=inst_b, user=self.alumno_b1, role='student')

        # Preguntas y Opciones
        self.preg1 = Pregunta.objects.create(
            area=self.area_math,
            enunciado="¿Cuánto es 2 + 2?",
            tipo="seleccion_unica",
            dificultad="facil",
            competencia="interpretar"
        )
        self.opc1_correcta = OpcionRespuesta.objects.create(pregunta=self.preg1, texto="4", es_correcta=True)
        self.opc1_falsa = OpcionRespuesta.objects.create(pregunta=self.preg1, texto="5", es_correcta=False)

        self.preg2 = Pregunta.objects.create(
            area=self.area_lectura,
            enunciado="¿Cuál es la idea principal del texto?",
            tipo="seleccion_unica",
            dificultad="media",
            competencia="argumentar"
        )
        self.opc2_correcta = OpcionRespuesta.objects.create(pregunta=self.preg2, texto="Idea A", es_correcta=True)
        self.opc2_falsa = OpcionRespuesta.objects.create(pregunta=self.preg2, texto="Idea B", es_correcta=False)

        # Simulacro para Alumno A1
        self.sim_a1 = Simulacro.objects.create(usuario=self.alumno_a1, puntaje_total=100.0, completado=True)
        DetalleSimulacro.objects.create(simulacro=self.sim_a1, pregunta=self.preg1, opcion_seleccionada=self.opc1_correcta, es_correcta=True)
        DetalleSimulacro.objects.create(simulacro=self.sim_a1, pregunta=self.preg2, opcion_seleccionada=self.opc2_correcta, es_correcta=True)

        # Simulacro para Alumno B1
        self.sim_b1 = Simulacro.objects.create(usuario=self.alumno_b1, puntaje_total=0.0, completado=True)
        DetalleSimulacro.objects.create(simulacro=self.sim_b1, pregunta=self.preg1, opcion_seleccionada=self.opc1_falsa, es_correcta=False)
        DetalleSimulacro.objects.create(simulacro=self.sim_b1, pregunta=self.preg2, opcion_seleccionada=self.opc2_falsa, es_correcta=False)

    def test_multi_tenant_isolation_teacher_dashboard(self):
        # Docente A consulta su dashboard
        self.client.force_authenticate(user=self.docente_colegio_a)
        res = self.client.get('/api/estadisticas/docente/dashboard-general/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['colegio'], "Colegio San José")
        self.assertEqual(res.data['total_estudiantes_registrados'], 1)
        self.assertEqual(res.data['proyeccion_icfes']['puntaje_global_proyectado'], 500.0)

    def test_docente_con_dos_membresias_ve_ambas_instituciones_de_forma_estable(self):
        inst_norte = Institution.objects.create(name="Colegio Norte")
        alumno_norte = User.objects.create_user(
            email="alumno.norte@norte.edu.co", password="Password123!", grade="11A",
        )
        InstitutionMembership.objects.create(institution=inst_norte, user=alumno_norte, role='student')
        InstitutionMembership.objects.create(institution=inst_norte, user=self.docente_colegio_a, role='teacher')

        self.client.force_authenticate(user=self.docente_colegio_a)
        res = self.client.get('/api/estadisticas/docente/dashboard-general/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['colegio'], "Colegio Norte, Colegio San José")

        res = self.client.get(f'/api/estadisticas/docente/estudiantes/{alumno_norte.id}/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        res = self.client.get(f'/api/estadisticas/docente/estudiantes/{self.alumno_b1.id}/')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_docente_en_a_y_b_consulta_solo_estudiantes_de_ambas_instituciones(self):
        inst_b = Institution.objects.get(name="Colegio Nuevo Horizonte")
        InstitutionMembership.objects.create(institution=inst_b, user=self.docente_colegio_a, role='teacher')
        inst_c = Institution.objects.create(name="Colegio Lejano")
        alumno_c = User.objects.create_user(
            email="alumno@lejano.edu.co", password="Password123!",
            school="Colegio San José", grade="11A",
        )
        InstitutionMembership.objects.create(institution=inst_c, user=alumno_c, role='student')
        Simulacro.objects.create(usuario=alumno_c, puntaje_total=300.0, completado=True)

        self.client.force_authenticate(user=self.docente_colegio_a)
        res = self.client.get('/api/estadisticas/docente/dashboard-general/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['colegio'], "Colegio Nuevo Horizonte, Colegio San José")
        self.assertEqual(res.data['total_estudiantes_registrados'], 2)
        self.assertEqual(res.data['total_simulacros_completados'], 2)

        res = self.client.get('/api/estadisticas/docente/estudiantes/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual({e['id'] for e in res.data['estudiantes']}, {self.alumno_a1.id, self.alumno_b1.id})

        res = self.client.get(f'/api/estadisticas/docente/estudiantes/{self.alumno_b1.id}/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        res = self.client.get(f'/api/estadisticas/docente/estudiantes/{alumno_c.id}/')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_multi_tenant_isolation_student_detail_forbidden(self):
        # Docente A intenta consultar la ficha del Alumno B1 (de otro colegio) -> Debe retornar 403
        self.client.force_authenticate(user=self.docente_colegio_a)
        res = self.client.get(f'/api/estadisticas/docente/estudiantes/{self.alumno_b1.id}/')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_multi_tenant_student_detail_allowed_same_school(self):
        # Docente A consulta a Alumno A1 (su colegio) -> Permitido 200 OK
        self.client.force_authenticate(user=self.docente_colegio_a)
        res = self.client.get(f'/api/estadisticas/docente/estudiantes/{self.alumno_a1.id}/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['estudiante']['school'], "Colegio San José")

    def test_multi_tenant_teacher_without_school_gets_no_cross_institution_data(self):
        docente_sin_colegio = User.objects.create_user(
            email="docente.sin.colegio@saberly.co",
            password="Password123!",
            first_name="Docente Sin Colegio",
            is_teacher=True,
        )
        self.client.force_authenticate(user=docente_sin_colegio)
        urls = [
            '/api/estadisticas/docente/dashboard-general/',
            '/api/estadisticas/docente/debilidades-grupales/',
            '/api/estadisticas/docente/estudiantes/',
            f'/api/estadisticas/docente/estudiantes/{self.alumno_b1.id}/',
        ]
        for url in urls:
            with self.subTest(url=url):
                res = self.client.get(url)
                self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
                self.assertNotIn(self.alumno_b1.email, str(res.data))
                self.assertNotIn(self.alumno_a1.email, str(res.data))

    def test_multi_tenant_texto_de_colegio_sin_membresia_no_da_acceso(self):
        # Mismo User.school pero sin membresía del estudiante en la institución del docente
        alumno_fantasma = User.objects.create_user(
            email="fantasma@sanjose.edu.co", password="Password123!",
            school="Colegio San José", grade="11A",
        )
        self.client.force_authenticate(user=self.docente_colegio_a)
        res = self.client.get(f'/api/estadisticas/docente/estudiantes/{alumno_fantasma.id}/')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_membresia_es_autoridad_aunque_texto_de_colegio_difiera(self):
        # La membresía en la institución del docente concede acceso; User.school es solo descriptivo
        alumno_otro_texto = User.objects.create_user(
            email="otrotexto@sanjose.edu.co", password="Password123!",
            school="Colegio Diferente", grade="11A",
        )
        InstitutionMembership.objects.create(
            institution=Institution.objects.get(name="Colegio San José"),
            user=alumno_otro_texto, role='student',
        )
        self.client.force_authenticate(user=self.docente_colegio_a)
        res = self.client.get(f'/api/estadisticas/docente/estudiantes/{alumno_otro_texto.id}/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)

    def test_content_admin_no_accede_a_datos_privados_de_estudiantes(self):
        self.client.force_authenticate(user=self.admin_saberly)
        res = self.client.get(f'/api/estadisticas/docente/estudiantes/{self.alumno_b1.id}/')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        res = self.client.get('/api/estadisticas/docente/estudiantes/')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_actores_sin_rol_docente_no_ven_detalle_de_estudiante(self):
        staff_puro = User.objects.create_user(
            email="staff.puro@saberly.co", password="Password123!", is_staff=True,
        )
        url = f'/api/estadisticas/docente/estudiantes/{self.alumno_b1.id}/'
        for actor in (self.alumno_a1, staff_puro):
            with self.subTest(actor=actor.email):
                self.client.force_authenticate(user=actor)
                res = self.client.get(url)
                self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
                self.assertNotIn(self.alumno_b1.email, str(res.data))

    def test_docente_con_texto_pero_sin_membresia_no_ve_estudiantes(self):
        docente_sin_membresia = User.objects.create_user(
            email="docente.nomembresia@sanjose.edu.co", password="Password123!",
            is_teacher=True, school="Colegio San José",
        )
        self.client.force_authenticate(user=docente_sin_membresia)
        res = self.client.get('/api/estadisticas/docente/estudiantes/')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        res = self.client.get(f'/api/estadisticas/docente/estudiantes/{self.alumno_a1.id}/')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_saberly_admin_macro_dashboard(self):
        # Admin Global consulta macro analítica
        self.client.force_authenticate(user=self.admin_saberly)
        res = self.client.get('/api/estadisticas/admin/macro-dashboard/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['adopcion_plataforma']['colegios_activos'], 2)
        self.assertEqual(res.data['adopcion_plataforma']['total_estudiantes'], 2)

    def test_macro_dashboard_body_solo_agregados_sin_datos_personales(self):
        self.client.force_authenticate(user=self.admin_saberly)
        res = self.client.get('/api/estadisticas/admin/macro-dashboard/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body = str(res.data)
        self.assertNotIn('@', body)
        for alumno in User.objects.filter(is_teacher=False, is_superuser=False).exclude(id=self.admin_saberly.id):
            self.assertNotIn(alumno.email, body)
        self.assertTrue(
            {'colegios_activos', 'total_estudiantes', 'total_simulacros_completados', 'promedio_nacional_simulacros'}
            <= set(res.data['adopcion_plataforma'].keys())
        )
        claves = set()

        def recolectar_claves(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    claves.add(str(k).lower())
                    recolectar_claves(v)
            elif isinstance(obj, (list, tuple)):
                for item in obj:
                    recolectar_claves(item)

        recolectar_claves(res.data)
        for personal in ('email', 'full_name', 'user_id', 'usuario', 'usuario_id', 'nombre', 'username'):
            self.assertNotIn(personal, claves)


class AdminAdopcionColegiosPrivacyTests(TestCase):
    """El endpoint de adopción por colegios solo devuelve el agregado nacional."""

    URL = '/api/estadisticas/admin/adopcion-colegios/'

    def setUp(self):
        self.client = APIClient()
        inst_a = Institution.objects.create(name="Colegio Privado A")
        inst_b = Institution.objects.create(name="Colegio Privado B")
        # Alumno vinculado a dos colegios: debe contarse una sola vez.
        self.alumno_multi = User.objects.create_user(email="alumno.multi@test.co", password="Password123!")
        InstitutionMembership.objects.create(institution=inst_a, user=self.alumno_multi, role='student')
        InstitutionMembership.objects.create(institution=inst_b, user=self.alumno_multi, role='student')
        alumno_b = User.objects.create_user(email="alumno.b.adop@test.co", password="Password123!")
        InstitutionMembership.objects.create(institution=inst_a, user=alumno_b, role='student')
        # Alumno inactivo: no debe contarse.
        inactivo = User.objects.create_user(email="inactivo.adop@test.co", password="Password123!", is_active=False)
        InstitutionMembership.objects.create(institution=inst_a, user=inactivo, role='student')
        self.docente = User.objects.create_user(email="docente.adop@test.co", password="Password123!", is_teacher=True)
        InstitutionMembership.objects.create(institution=inst_b, user=self.docente, role='teacher')
        self.content_admin = User.objects.create_user(
            email="content.adop@test.co", password="Password123!", is_staff=True, is_content_admin=True,
        )

    def test_admin_recibe_tres_indicadores_nacionales_sin_duplicar(self):
        self.client.force_authenticate(user=self.content_admin)
        res = self.client.get(self.URL)
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data, {'total_colegios': 2, 'total_estudiantes': 2, 'total_docentes': 1})

    def test_respuesta_sin_detalle_por_colegio_ni_datos_personales(self):
        self.client.force_authenticate(user=self.content_admin)
        res = self.client.get(self.URL)
        self.assertEqual(set(res.data.keys()), {'total_colegios', 'total_estudiantes', 'total_docentes'})
        self.assertTrue(all(isinstance(v, int) for v in res.data.values()))
        contenido = res.content.decode()
        self.assertNotIn('Colegio Privado', contenido)
        self.assertNotIn('@', contenido)

    def test_docente_y_anonimo_no_acceden(self):
        self.client.force_authenticate(user=self.docente)
        self.assertEqual(self.client.get(self.URL).status_code, status.HTTP_403_FORBIDDEN)
        self.client.force_authenticate(user=None)
        self.assertIn(self.client.get(self.URL).status_code,
                      (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))


class ContentAdminPrivacyBoundaryTests(TestCase):
    """content_admin (con o sin rol docente) no tiene acceso global a datos privados de estudiantes."""

    def setUp(self):
        self.client = APIClient()
        inst_a = Institution.objects.create(name="Colegio A")
        inst_b = Institution.objects.create(name="Colegio B")
        self.alumno_a = User.objects.create_user(email="alumno.a@test.co", password="Password123!", grade="11A")
        self.alumno_b = User.objects.create_user(email="alumno.b@test.co", password="Password123!", grade="11B")
        InstitutionMembership.objects.create(institution=inst_a, user=self.alumno_a, role='student')
        InstitutionMembership.objects.create(institution=inst_b, user=self.alumno_b, role='student')
        for alumno in (self.alumno_a, self.alumno_b):
            Simulacro.objects.create(usuario=alumno, puntaje_total=200.0, completado=True)

        self.docente_a = User.objects.create_user(email="docente.a@test.co", password="Password123!", is_teacher=True)
        InstitutionMembership.objects.create(institution=inst_a, user=self.docente_a, role='teacher')

        self.content_admin = User.objects.create_user(
            email="content@test.co", password="Password123!", is_staff=True, is_content_admin=True,
        )
        self.content_admin_docente_sin_membresia = User.objects.create_user(
            email="content.docente@test.co", password="Password123!",
            is_staff=True, is_content_admin=True, is_teacher=True,
        )
        self.content_admin_docente_a = User.objects.create_user(
            email="content.docente.a@test.co", password="Password123!",
            is_staff=True, is_content_admin=True, is_teacher=True,
        )
        InstitutionMembership.objects.create(institution=inst_a, user=self.content_admin_docente_a, role='teacher')

        self.docente_sin_membresia = User.objects.create_user(
            email="docente.nm@test.co", password="Password123!", is_teacher=True, school="Colegio A",
        )
        self.alumno_school_a_sin_membresia = User.objects.create_user(
            email="sin.membresia@test.co", password="Password123!", school="Colegio A", grade="11A",
        )

        self.emails_privados = [self.alumno_a.email, self.alumno_b.email]

    def _urls(self, alumno_id):
        return [
            '/api/estadisticas/docente/dashboard-general/',
            '/api/estadisticas/docente/debilidades-grupales/',
            '/api/estadisticas/docente/estudiantes/',
            f'/api/estadisticas/docente/estudiantes/{alumno_id}/',
        ]

    def test_content_admin_sin_membresia_recibe_403_en_datos_privados(self):
        for actor in (self.content_admin, self.content_admin_docente_sin_membresia):
            self.client.force_authenticate(user=actor)
            for url in self._urls(self.alumno_a.id):
                with self.subTest(actor=actor.email, url=url):
                    res = self.client.get(url)
                    self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
                    for email in self.emails_privados:
                        self.assertNotIn(email, str(res.data))
            with self.subTest(actor=actor.email, url='taller-refuerzo'):
                res = self.client.post('/api/estadisticas/docente/generar-taller-refuerzo/', {}, format='json')
                self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_docente_con_membresia_A_solo_ve_estudiantes_de_A(self):
        for actor in (self.docente_a, self.content_admin_docente_a):
            self.client.force_authenticate(user=actor)
            with self.subTest(actor=actor.email, url='estudiantes'):
                res = self.client.get('/api/estadisticas/docente/estudiantes/')
                self.assertEqual(res.status_code, status.HTTP_200_OK)
                self.assertEqual({e['id'] for e in res.data['estudiantes']}, {self.alumno_a.id})
            with self.subTest(actor=actor.email, url='dashboard'):
                res = self.client.get('/api/estadisticas/docente/dashboard-general/')
                self.assertEqual(res.status_code, status.HTTP_200_OK)
                self.assertEqual(res.data['total_estudiantes_registrados'], 1)
                self.assertEqual(res.data['colegio'], "Colegio A")
            with self.subTest(actor=actor.email, url='detalle-propio-colegio'):
                res = self.client.get(f'/api/estadisticas/docente/estudiantes/{self.alumno_a.id}/')
                self.assertEqual(res.status_code, status.HTTP_200_OK)
            with self.subTest(actor=actor.email, url='detalle-otro-colegio'):
                res = self.client.get(f'/api/estadisticas/docente/estudiantes/{self.alumno_b.id}/')
                self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
                self.assertNotIn(self.alumno_b.email, str(res.data))

    def test_sin_membresia_con_rol_docente_o_texto_de_colegio_recibe_403(self):
        for actor in (self.docente_sin_membresia, self.alumno_school_a_sin_membresia):
            self.client.force_authenticate(user=actor)
            for url in self._urls(self.alumno_a.id):
                with self.subTest(actor=actor.email, url=url):
                    res = self.client.get(url)
                    self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
                    for email in self.emails_privados:
                        self.assertNotIn(email, str(res.data))

    def test_content_admin_conserva_funciones_administrativas_sin_datos_personales(self):
        for actor in (self.content_admin, self.content_admin_docente_sin_membresia):
            self.client.force_authenticate(user=actor)
            for url in ('/api/estadisticas/admin/macro-dashboard/', '/api/estadisticas/admin/salud-preguntas/'):
                with self.subTest(actor=actor.email, url=url):
                    res = self.client.get(url)
                    self.assertEqual(res.status_code, status.HTTP_200_OK)
                    for email in self.emails_privados:
                        self.assertNotIn(email, str(res.data))
