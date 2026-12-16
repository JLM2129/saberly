from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from apps.juegos.models import PartidaDesafio, Sala
from apps.preguntas.models import Area, OpcionRespuesta, Pregunta
from apps.users.models import Institution

User = get_user_model()


class JuegosScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = Area.objects.create(nombre='Ciencias')
        cls.student = User.objects.create_user(email='juegos@test.com', password='pw')
        cls.general = [
            Pregunta.objects.create(
                area=cls.area, enunciado=f'General {i}', dificultad=dif,
                scope='general', eligibility_status='eligible', active=True,
            )
            for i, dif in enumerate(['facil', 'media', 'dificil'])
        ]
        school = Institution.objects.create(name='Colegio privado')
        cls.private = Pregunta.objects.create(
            area=cls.area, enunciado='Privada de la escuela', dificultad='facil',
            scope='institutional', origin='teacher', institution=school,
            institutional_status='draft', active=True,
        )
        cls.general_ids = {q.pk for q in cls.general}

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.student)

    def assertOnlyGeneral(self, ids):
        self.assertNotIn(self.private.pk, ids)
        self.assertTrue(ids <= self.general_ids)

    def test_quick_questions_exclude_private_institutional(self):
        response = self.client.get('/api/juegos/quick-questions/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertOnlyGeneral({item['id'] for item in response.data})

    def test_millionaire_questions_exclude_private_institutional(self):
        response = self.client.get('/api/juegos/millionaire-questions/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids = {item['id'] for item in response.data}
        self.assertOnlyGeneral(ids)
        self.assertEqual(ids, self.general_ids)

    def test_streak_questions_exclude_private_institutional(self):
        response = self.client.get('/api/juegos/streak-questions/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertOnlyGeneral({item['id'] for item in response.data})

    def test_multiplayer_room_only_stores_general_questions(self):
        response = self.client.post('/api/juegos/salas/crear/', {'num_preguntas': 10}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        sala = Sala.objects.get(creador=self.student)
        self.assertOnlyGeneral(set(sala.preguntas_ids))
        self.assertEqual(set(sala.preguntas_ids), self.general_ids)


class DuelRoomPrivacyTests(TestCase):
    def setUp(self):
        area = Area.objects.create(nombre='Lectura')
        Pregunta.objects.create(
            area=area, enunciado='General sala', dificultad='facil',
            scope='general', eligibility_status='eligible', active=True,
        )
        self.host = User.objects.create_user(email='host-sala@test.com', password='pw')
        self.guest = User.objects.create_user(email='guest-sala@test.com', password='pw')
        self.outsider = User.objects.create_user(email='outsider-sala@test.com', password='pw')
        self.client = APIClient()
        self.client.force_authenticate(self.host)
        response = self.client.post('/api/juegos/salas/crear/', {'num_preguntas': 1}, format='json')
        self.codigo = response.data['codigo']

    def assertNoEmails(self, data):
        body = str(data)
        for mail in ['host-sala@test.com', 'guest-sala@test.com', 'outsider-sala@test.com', '@test.com']:
            self.assertNotIn(mail, body)

    def test_create_response_uses_aliases_and_host_flag_without_emails(self):
        response = self.client.get(f'/api/juegos/salas/{self.codigo}/status/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNoEmails(response.data)
        self.assertNotIn('creador_email', response.data)
        self.assertTrue(response.data['es_creador'])
        self.assertEqual(response.data['participantes'][0]['alias'], 'Jugador 1')
        self.assertTrue(response.data['participantes'][0]['es_creador'])
        self.assertTrue(response.data['participantes'][0]['es_yo'])

    def test_joined_guest_sees_own_flags_and_no_host_email(self):
        self.client.force_authenticate(self.guest)
        response = self.client.post('/api/juegos/salas/unirse/', {'codigo': self.codigo}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNoEmails(response.data)
        self.assertFalse(response.data['es_creador'])
        by_alias = {p['alias']: p for p in response.data['participantes']}
        self.assertEqual(sorted(by_alias), ['Jugador 1', 'Jugador 2'])
        self.assertTrue(by_alias['Jugador 1']['es_creador'])
        self.assertFalse(by_alias['Jugador 1']['es_yo'])
        self.assertTrue(by_alias['Jugador 2']['es_yo'])
        self.assertFalse(by_alias['Jugador 2']['es_creador'])

    def test_non_participant_cannot_read_room_status(self):
        self.client.force_authenticate(self.outsider)
        response = self.client.get(f'/api/juegos/salas/{self.codigo}/status/')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNoEmails(response.data)
        self.assertNotIn('participantes', response.data)


class DuelAnswerTests(TestCase):
    """Respuestas de duelo: la corrección se decide en el backend, nunca por el cliente."""

    def setUp(self):
        area = Area.objects.create(nombre='Matemáticas')
        self.pregunta = Pregunta.objects.create(
            area=area, enunciado='Pregunta activa', dificultad='facil',
            scope='general', eligibility_status='eligible', active=True,
        )
        self.correcta = OpcionRespuesta.objects.create(pregunta=self.pregunta, texto='Correcta', es_correcta=True)
        self.incorrecta = OpcionRespuesta.objects.create(pregunta=self.pregunta, texto='Incorrecta', es_correcta=False)
        otra = Pregunta.objects.create(
            area=area, enunciado='Otra pregunta', dificultad='facil',
            scope='general', eligibility_status='eligible', active=True,
        )
        self.opcion_otra = OpcionRespuesta.objects.create(pregunta=otra, texto='Ajena', es_correcta=True)

        self.host = User.objects.create_user(email='host-duelo@test.com', password='pw')
        self.guest = User.objects.create_user(email='guest-duelo@test.com', password='pw')
        self.outsider = User.objects.create_user(email='outsider-duelo@test.com', password='pw')
        self.client = APIClient()
        self.client.force_authenticate(self.host)
        codigo = self.client.post('/api/juegos/salas/crear/', {'num_preguntas': 1}, format='json').data['codigo']
        self.codigo = codigo
        self.sala = Sala.objects.get(codigo=codigo)
        self.client.force_authenticate(self.guest)
        self.client.post('/api/juegos/salas/unirse/', {'codigo': codigo}, format='json')
        self.client.force_authenticate(self.host)
        self.sala.preguntas_ids = [self.pregunta.id]
        self.sala.num_preguntas = 1
        self.sala.estado = 'PLAYING'
        self.sala.save()

    def responder(self, user, payload, codigo=None):
        self.client.force_authenticate(user)
        return self.client.post(f'/api/juegos/salas/{codigo or self.codigo}/responder/', payload, format='json')

    def puntajes(self):
        return {p.usuario_id: p.puntaje for p in self.sala.participantes.all()}

    def test_unknown_room_returns_404(self):
        response = self.responder(self.host, {'opcion_id': self.correcta.id}, codigo='NOEXIS')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data, {'error': 'Sala no encontrada'})

    def test_outsider_is_rejected_without_changing_state(self):
        response = self.responder(self.outsider, {'opcion_id': self.correcta.id})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data, {'error': 'No eres participante de esta sala'})
        self.assertEqual(set(self.puntajes().values()), {0})
        self.assertEqual(self.sala.participantes.filter(respondio_actual=True).count(), 0)

    def test_answer_in_lobby_is_rejected(self):
        self.sala.estado = 'LOBBY'
        self.sala.save()
        response = self.responder(self.host, {'opcion_id': self.correcta.id})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(self.puntajes().values()), {0})

    def test_correct_option_scores_on_server(self):
        response = self.responder(self.host, {'opcion_id': self.correcta.id})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {'status': 'Ganaste el punto'})
        self.assertEqual(self.puntajes()[self.host.id], 100)

    def test_wrong_option_scores_nothing_and_does_not_reveal_correct_answer(self):
        response = self.responder(self.guest, {'opcion_id': self.incorrecta.id})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn('es_correcta', str(response.data))
        self.assertEqual(self.puntajes()[self.guest.id], 0)
        self.assertTrue(self.sala.participantes.get(usuario=self.guest).respondio_actual)

    def test_client_claim_of_correctness_is_ignored(self):
        response = self.responder(self.guest, {'es_correcta': True})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data, {'error': 'opcion_id inválido'})
        self.assertEqual(set(self.puntajes().values()), {0})

    def test_option_from_another_question_is_rejected(self):
        response = self.responder(self.host, {'opcion_id': self.opcion_otra.id})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(self.puntajes().values()), {0})

    def test_malformed_option_ids_return_400(self):
        for payload in ({'opcion_id': 'abc'}, {'opcion_id': True}, {}):
            response = self.responder(self.host, payload)
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, payload)
        self.assertEqual(set(self.puntajes().values()), {0})

    def test_only_creator_can_skip_and_skip_awards_no_points(self):
        response = self.responder(self.guest, {'saltar': True})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(set(self.puntajes().values()), {0})

        response = self.responder(self.host, {'saltar': True})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.puntajes()[self.host.id], 0)

    def test_status_during_play_hides_correctness_flags(self):
        self.client.force_authenticate(self.guest)
        response = self.client.get(f'/api/juegos/salas/{self.codigo}/status/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        opciones = response.data['pregunta_actual']['opciones']
        self.assertEqual({o['texto'] for o in opciones}, {'Correcta', 'Incorrecta'})
        self.assertNotIn('es_correcta', str(response.data))

    def test_iniciar_unknown_room_returns_404(self):
        response = self.client.post('/api/juegos/salas/NOEXIS/iniciar/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class DuelPenaltySkipTests(TestCase):
    """El creador penalizado puede saltar sin puntos; la penalización sigue bloqueando respuestas normales."""

    def setUp(self):
        area = Area.objects.create(nombre='Lectura')
        self.preguntas, self.correctas, self.incorrectas = [], [], []
        for i in range(3):
            pregunta = Pregunta.objects.create(
                area=area, enunciado=f'Pregunta {i}', dificultad='facil',
                scope='general', eligibility_status='eligible', active=True,
            )
            self.preguntas.append(pregunta)
            self.correctas.append(OpcionRespuesta.objects.create(pregunta=pregunta, texto='Correcta', es_correcta=True))
            self.incorrectas.append(OpcionRespuesta.objects.create(pregunta=pregunta, texto='Incorrecta', es_correcta=False))

        self.host = User.objects.create_user(email='host-penal@test.com', password='pw')
        self.guest = User.objects.create_user(email='guest-penal@test.com', password='pw')
        self.client = APIClient()
        self.client.force_authenticate(self.host)
        self.codigo = self.client.post('/api/juegos/salas/crear/', {'num_preguntas': 1}, format='json').data['codigo']
        self.client.force_authenticate(self.guest)
        self.client.post('/api/juegos/salas/unirse/', {'codigo': self.codigo}, format='json')
        self.sala = Sala.objects.get(codigo=self.codigo)
        self.sala.preguntas_ids = [p.id for p in self.preguntas]
        self.sala.num_preguntas = len(self.preguntas)
        self.sala.estado = 'PLAYING'
        self.sala.save()

        # Ronda 1: el anfitrión falla (queda penalizado para la ronda 2) y el invitado acierta.
        self.responder(self.host, {'opcion_id': self.incorrectas[0].id})
        self.responder(self.guest, {'opcion_id': self.correctas[0].id})
        self.sala.refresh_from_db()
        self.assertEqual(self.sala.pregunta_actual_idx, 1)
        self.assertEqual(self.sala.participantes.get(usuario=self.host).bloqueado_hasta_pregunta, 1)

    def responder(self, user, payload):
        self.client.force_authenticate(user)
        return self.client.post(f'/api/juegos/salas/{self.codigo}/responder/', payload, format='json')

    def puntajes(self):
        return {p.usuario_id: p.puntaje for p in self.sala.participantes.all()}

    def test_penalized_host_can_skip_without_points_and_room_advances(self):
        response = self.responder(self.host, {'saltar': True})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {'status': 'Pregunta saltada'})

        self.sala.refresh_from_db()
        self.assertEqual(self.sala.estado, 'PLAYING')
        self.assertEqual(self.sala.pregunta_actual_idx, 2)
        self.assertEqual(self.puntajes()[self.host.id], 0)
        self.assertEqual(self.puntajes()[self.guest.id], 100)
        self.assertEqual(self.sala.participantes.filter(respondio_actual=True).count(), 0)

    def test_host_who_already_answered_wrongly_can_skip_without_points(self):
        # Ronda 1 limpia: el anfitrión falla y el invitado sigue activo, así que la ronda no avanza.
        self.sala.participantes.update(respondio_actual=False, bloqueado_hasta_pregunta=-1, puntaje=0)
        self.sala.pregunta_actual_idx = 0
        self.sala.save()
        response = self.responder(self.host, {'opcion_id': self.incorrectas[0].id})
        self.assertEqual(response.data, {'status': 'Fallaste, estás bloqueado por una pregunta'})
        self.assertTrue(self.sala.participantes.get(usuario=self.host).respondio_actual)

        response = self.responder(self.host, {'saltar': True})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {'status': 'Pregunta saltada'})

        self.sala.refresh_from_db()
        self.assertEqual(self.sala.pregunta_actual_idx, 1)
        self.assertEqual(self.sala.estado, 'PLAYING')
        self.assertEqual(self.puntajes(), {self.host.id: 0, self.guest.id: 0})
        self.assertEqual(self.sala.participantes.filter(respondio_actual=True).count(), 0)

    def test_guest_who_already_answered_wrongly_cannot_skip(self):
        self.sala.participantes.update(respondio_actual=False, bloqueado_hasta_pregunta=-1, puntaje=0)
        self.sala.pregunta_actual_idx = 0
        self.sala.save()
        self.responder(self.guest, {'opcion_id': self.incorrectas[0].id})

        response = self.responder(self.guest, {'saltar': True})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data, {'error': 'Solo el creador puede saltar la pregunta'})

        self.sala.refresh_from_db()
        self.assertEqual(self.sala.pregunta_actual_idx, 0)
        self.assertEqual(self.puntajes(), {self.host.id: 0, self.guest.id: 0})

    def test_penalized_host_still_cannot_answer_normally(self):
        response = self.responder(self.host, {'opcion_id': self.correctas[1].id})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data, {'error': 'Estás penalizado'})

        self.sala.refresh_from_db()
        self.assertEqual(self.sala.pregunta_actual_idx, 1)
        self.assertEqual(self.puntajes()[self.host.id], 0)

    def test_penalized_participant_cannot_answer_or_skip(self):
        # En la ronda 2 el invitado falla; como el anfitrión sigue penalizado, no quedan jugadores activos
        # y la partida avanza a la pregunta 3, donde el invitado queda penalizado.
        response = self.responder(self.guest, {'opcion_id': self.incorrectas[1].id})
        self.assertEqual(response.data, {'status': 'Nadie más puede responder, siguiente pregunta'})
        self.sala.refresh_from_db()
        self.assertEqual(self.sala.pregunta_actual_idx, 2)
        self.assertEqual(self.sala.participantes.get(usuario=self.guest).bloqueado_hasta_pregunta, 2)

        response = self.responder(self.guest, {'opcion_id': self.correctas[2].id})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data, {'error': 'Estás penalizado'})

        response = self.responder(self.guest, {'saltar': True})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data, {'error': 'Solo el creador puede saltar la pregunta'})

        self.sala.refresh_from_db()
        self.assertEqual(self.sala.pregunta_actual_idx, 2)
        self.assertEqual(self.puntajes()[self.guest.id], 100)


class HighScoresPrivacyTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email='ranking-a@test.com', password='pw', school='Colegio Privado X')
        self.other = get_user_model().objects.create_user(email='ranking-b@test.com', password='pw')
        PartidaDesafio.objects.create(usuario=self.user, tipo_juego='quick', puntaje_total=900, max_combo=4)
        PartidaDesafio.objects.create(usuario=self.other, tipo_juego='streak', puntaje_total=500, max_combo=2)
        self.client = APIClient()
        self.client.force_authenticate(self.other)

    def test_ranking_body_omits_user_identifiers_and_personal_data(self):
        response = self.client.get('/api/juegos/high-scores/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        for item in response.data:
            self.assertNotIn('usuario', item)
            self.assertNotIn('email', item)
            self.assertNotIn('school', item)
        self.assertNotIn('ranking-a@test.com', str(response.data))
        self.assertNotIn('Colegio Privado X', str(response.data))

    def test_ranking_stays_operational_ordered_and_limited(self):
        response = self.client.get('/api/juegos/high-scores/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item['puntaje_total'] for item in response.data], [900, 500])
        self.assertEqual(response.data[0]['tipo_juego'], 'quick')
        self.assertEqual(response.data[0]['max_combo'], 4)
        self.assertIn('fecha', response.data[0])

    def test_ranking_requires_authentication(self):
        self.client.force_authenticate(None)
        response = self.client.get('/api/juegos/high-scores/')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class MisPartidasOwnershipTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email='mine-a@test.com', password='pw')
        self.other = get_user_model().objects.create_user(email='mine-b@test.com', password='pw')
        self.own = PartidaDesafio.objects.create(usuario=self.user, tipo_juego='quick', puntaje_total=300)
        PartidaDesafio.objects.create(usuario=self.other, tipo_juego='bomb', puntaje_total=777)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_mis_partidas_returns_only_own_games(self):
        response = self.client.get('/api/juegos/mis-partidas/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item['id'] for item in response.data], [self.own.id])
        self.assertEqual(response.data[0]['puntaje_total'], 300)
        self.assertNotIn('777', str(response.data))
        self.assertNotIn('mine-b@test.com', str(response.data))
