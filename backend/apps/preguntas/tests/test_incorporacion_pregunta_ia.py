from django.contrib.auth import get_user_model
from django.db.models.deletion import ProtectedError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from apps.preguntas.models import (
    Area,
    IncorporacionPreguntaIA,
    Pregunta,
    PreguntaIA,
)


User = get_user_model()


class IncorporacionPreguntaIATests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='incorporation@test.com',
            password='test-password',
        )
        self.area = Area.objects.create(nombre='Área de incorporación')
        self.pregunta_ia = self.create_ai_question('Pregunta IA origen')
        self.pregunta = self.create_official_question('Pregunta oficial destino')

    def create_ai_question(self, enunciado):
        return PreguntaIA.objects.create(
            usuario=self.user,
            debilidad_objetivo='Debilidad de prueba',
            area=self.area,
            enunciado=enunciado,
        )

    def create_official_question(self, enunciado):
        return Pregunta.objects.create(
            area=self.area,
            enunciado=enunciado,
            active=False,
        )

    def test_creates_incorporation_with_valid_source_and_destination(self):
        before_create = timezone.now()

        incorporation = IncorporacionPreguntaIA.objects.create(
            pregunta_ia=self.pregunta_ia,
            pregunta=self.pregunta,
        )

        self.assertEqual(incorporation.pregunta_ia, self.pregunta_ia)
        self.assertEqual(incorporation.pregunta, self.pregunta)
        self.assertGreaterEqual(incorporation.creada_at, before_create)
        self.assertEqual(
            self.pregunta_ia.incorporacion,
            incorporation,
        )
        self.assertEqual(
            self.pregunta.incorporacion_ia,
            incorporation,
        )

    def test_database_prevents_a_second_incorporation_for_same_ai_question(self):
        IncorporacionPreguntaIA.objects.create(
            pregunta_ia=self.pregunta_ia,
            pregunta=self.pregunta,
        )
        another_destination = self.create_official_question(
            'Segundo destino oficial',
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                IncorporacionPreguntaIA.objects.create(
                    pregunta_ia=self.pregunta_ia,
                    pregunta=another_destination,
                )

    def test_database_prevents_a_second_incorporation_for_same_official_question(self):
        IncorporacionPreguntaIA.objects.create(
            pregunta_ia=self.pregunta_ia,
            pregunta=self.pregunta,
        )
        another_source = self.create_ai_question('Segundo origen IA')

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                IncorporacionPreguntaIA.objects.create(
                    pregunta_ia=another_source,
                    pregunta=self.pregunta,
                )

    def test_deleting_incorporated_ai_question_is_protected(self):
        IncorporacionPreguntaIA.objects.create(
            pregunta_ia=self.pregunta_ia,
            pregunta=self.pregunta,
        )

        with self.assertRaises(ProtectedError):
            self.pregunta_ia.delete()

    def test_deleting_incorporated_official_question_is_protected(self):
        IncorporacionPreguntaIA.objects.create(
            pregunta_ia=self.pregunta_ia,
            pregunta=self.pregunta,
        )

        with self.assertRaises(ProtectedError):
            self.pregunta.delete()

    def test_historical_flags_do_not_create_incorporation_records(self):
        self.pregunta_ia.promocionada = True
        self.pregunta_ia.estado_validacion = 'aprobada'
        self.pregunta_ia.save(update_fields=['promocionada', 'estado_validacion'])

        self.assertEqual(IncorporacionPreguntaIA.objects.count(), 0)
        self.assertFalse(
            IncorporacionPreguntaIA.objects.filter(
                pregunta_ia=self.pregunta_ia,
            ).exists()
        )
