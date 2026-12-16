from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from apps.simulacros.models import Simulacro

User = get_user_model()


class SimulacroOwnershipTests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user(email='owner-sim@test.com', password='password123')
        self.intruder = User.objects.create_user(email='intruder-sim@test.com', password='password123')
        self.simulacro = Simulacro.objects.create(
            usuario=self.owner,
            puntaje_total=73.5,
            tiempo_usado_segundos=1200,
            completado=True,
        )
        self.client.force_authenticate(user=self.intruder)

    def test_other_user_cannot_read_simulacro_detail(self):
        response = self.client.get(f'/api/simulacros/historial/{self.simulacro.id}/')

        self.assertEqual(response.status_code, 404)
        body = response.content.decode()
        self.assertNotIn('owner-sim@test.com', body)
        self.assertNotIn('73.5', body)

    def test_other_user_cannot_finalize_simulacro(self):
        response = self.client.post(f'/api/simulacros/historial/{self.simulacro.id}/finalizar/', format='json')

        self.assertEqual(response.status_code, 404)
        self.simulacro.refresh_from_db()
        self.assertTrue(self.simulacro.completado)
        self.assertEqual(self.simulacro.puntaje_total, 73.5)

    def test_history_list_contains_only_own_simulacros(self):
        own = Simulacro.objects.create(usuario=self.intruder, completado=False)

        response = self.client.get('/api/simulacros/historial/')

        self.assertEqual(response.status_code, 200)
        ids = [item['id'] for item in response.data]
        self.assertEqual(ids, [own.id])
        self.assertNotIn('owner-sim@test.com', response.content.decode())
