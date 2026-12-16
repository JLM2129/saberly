import json
from unittest.mock import Mock, patch
import os

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import DatabaseError
from django.test import TestCase
from rest_framework.test import APIClient

from apps.preguntas.models import (
	Area,
	Flashcard,
	OpcionRespuesta,
	OpcionRespuestaIA,
	Pregunta,
	PreguntaIA,
	ProgresoDebilidad,
	SesionEntrenamiento,
	SubArea,
	IntentoEntrenamiento,
)
from apps.simulacros.models import DetalleSimulacro, Simulacro
from .ai_service import (
	AIProviderGenerationError,
	InvalidAIProviderResponseError,
	TutorAI,
)
from .ai_provider import get_model_name
from .flashcard_service import FlashcardService


User = get_user_model()


class AdaptiveTrainingContractTests(TestCase):
	def setUp(self):
		cache.clear()
		self.client = APIClient()
		self.user = User.objects.create_user(
			email='student@test.com',
			password='password123',
			first_name='Student'
		)
		self.admin = User.objects.create_user(
			email='admin@test.com',
			password='password123',
			first_name='Admin',
			is_staff=True,
			is_content_admin=True,
		)
		self.area = Area.objects.create(nombre='Matemáticas')
		self.subarea = SubArea.objects.create(area=self.area, nombre='Proporcionalidad')
		self.progreso = ProgresoDebilidad.objects.create(
			usuario=self.user,
			debilidad=self.subarea.nombre,
			area=self.area,
		)
		self.client.force_authenticate(user=self.user)

	def valid_generated_question(self):
		return {
			'enunciado': 'Si una cantidad se duplica, ¿qué ocurre con su proporción?',
			'dificultad': 'facil',
			'pista': 'Identifica la relación entre las cantidades.',
			'ejemplo': 'Un ejemplo guiado paso a paso.',
			'explicacion': 'La proporción conserva la relación indicada.',
			'opciones': [
				{'texto': 'Se duplica.', 'es_correcta': True},
				{'texto': 'Se reduce a la mitad.', 'es_correcta': False},
				{'texto': 'Permanece igual.', 'es_correcta': False},
				{'texto': 'No puede determinarse.', 'es_correcta': False},
			],
		}

	def test_generated_question_contract_requires_four_options_and_one_correct(self):
		question = self.valid_generated_question()
		self.assertIs(TutorAI.validar_pregunta_entrenamiento(question), question)

		invalid_cases = [
			('enunciado ausente', {'__remove_fields__': ['enunciado']}),
			('enunciado vacío', {'enunciado': ' \t '}),
			('enunciado no textual', {'enunciado': 42}),
			('opciones ausentes', {'__remove_fields__': ['opciones']}),
			('tres opciones', {'opciones': question['opciones'][:3]}),
			('cinco opciones', {'opciones': question['opciones'] + [question['opciones'][0]]}),
			('opción no diccionario', {'opciones': [*question['opciones'][:3], 'opción']}),
			('opción vacía', {'opciones': [
				{**question['opciones'][0], 'texto': '  '},
				*question['opciones'][1:],
			]}),
			('opción no textual', {'opciones': [
				{**question['opciones'][0], 'texto': 7},
				*question['opciones'][1:],
			]}),
			('opciones duplicadas con mayúsculas y espacios', {'opciones': [
				{**question['opciones'][0], 'texto': 'Respuesta repetida'},
				{**question['opciones'][1], 'texto': '  respuesta   REPETIDA  '},
				*question['opciones'][2:],
			]}),
			('indicador de corrección ausente', {'opciones': [
				{key: value for key, value in question['opciones'][0].items() if key != 'es_correcta'},
				*question['opciones'][1:],
			]}),
			('indicador cero', {'opciones': [
				{**question['opciones'][0], 'es_correcta': 0},
				*question['opciones'][1:],
			]}),
			('indicador uno', {'opciones': [
				{**question['opciones'][0], 'es_correcta': 1},
				*question['opciones'][1:],
			]}),
			('indicador textual', {'opciones': [
				{**question['opciones'][0], 'es_correcta': 'true'},
				*question['opciones'][1:],
			]}),
			('ninguna respuesta correcta', {'opciones': [
				{**option, 'es_correcta': False} for option in question['opciones']
			]}),
			('dos respuestas correctas', {'opciones': [
				{**option, 'es_correcta': index < 2}
				for index, option in enumerate(question['opciones'])
			]}),
			('dificultad ausente', {'__remove_fields__': ['dificultad']}),
			('dificultad nula', {'dificultad': None}),
			('dificultad inválida', {'dificultad': 'extrema'}),
			('pista ausente', {'__remove_fields__': ['pista']}),
			('pista vacía', {'pista': ''}),
			('ejemplo vacío', {'ejemplo': '  '}),
			('ejemplo ausente', {'__remove_fields__': ['ejemplo']}),
			('explicación vacía', {'explicacion': '\n'}),
			('explicación no textual', {'explicacion': ['texto']}),
			('explicación ausente', {'__remove_fields__': ['explicacion']}),
		]

		for case_name, changes in invalid_cases:
			with self.subTest(case=case_name):
				invalid = {**question, **{
					key: value for key, value in changes.items()
					if key != '__remove_fields__'
				}}
				for field in changes.get('__remove_fields__', []):
					invalid.pop(field)
				with self.assertRaises(ValueError):
					TutorAI.validar_pregunta_entrenamiento(invalid)

	def test_generated_question_contract_accepts_each_valid_difficulty(self):
		for difficulty, _ in Pregunta.DIFICULTAD_CHOICES:
			with self.subTest(difficulty=difficulty):
				question = {**self.valid_generated_question(), 'dificultad': difficulty}
				self.assertIs(TutorAI.validar_pregunta_entrenamiento(question), question)

	def test_generated_question_contract_does_not_require_curricular_competence(self):
		question = self.valid_generated_question()

		validated = TutorAI.validar_pregunta_entrenamiento(question)

		self.assertIs(validated, question)
		self.assertNotIn('competencia', validated)
		self.assertEqual(validated['enunciado'], question['enunciado'])
		self.assertEqual(validated['opciones'], question['opciones'])

	def test_training_generator_returns_valid_provider_question(self):
		tutor = TutorAI.__new__(TutorAI)
		tutor.client = Mock()
		tutor.model_name = 'test-model'
		tutor.client.models.generate_content.return_value = Mock(
			text=json.dumps(self.valid_generated_question())
		)

		result = tutor.generar_pregunta_entrenamiento('Proporcionalidad', 'facil')

		self.assertEqual(result, self.valid_generated_question())

	def test_training_generator_wraps_connection_errors(self):
		tutor = TutorAI.__new__(TutorAI)
		tutor.client = Mock()
		tutor.model_name = 'test-model'
		tutor.client.models.generate_content.side_effect = ConnectionError('private detail')

		with self.assertRaises(AIProviderGenerationError):
			tutor.generar_pregunta_entrenamiento('Proporcionalidad', 'facil')

	def test_training_generator_wraps_provider_exceptions(self):
		tutor = TutorAI.__new__(TutorAI)
		tutor.client = Mock()
		tutor.model_name = 'test-model'
		tutor.client.models.generate_content.side_effect = RuntimeError('private detail')

		with self.assertRaises(AIProviderGenerationError):
			tutor.generar_pregunta_entrenamiento('Proporcionalidad', 'facil')

	def test_training_generator_rejects_empty_provider_response(self):
		tutor = TutorAI.__new__(TutorAI)
		tutor.client = Mock()
		tutor.model_name = 'test-model'
		tutor.client.models.generate_content.return_value = Mock(text=' \n ')

		with self.assertRaises(InvalidAIProviderResponseError):
			tutor.generar_pregunta_entrenamiento('Proporcionalidad', 'facil')

	def test_training_generator_rejects_invalid_json_provider_response(self):
		tutor = TutorAI.__new__(TutorAI)
		tutor.client = Mock()
		tutor.model_name = 'test-model'
		tutor.client.models.generate_content.return_value = Mock(text='{invalid json')

		with self.assertLogs('apps.tutor.ai_service', level='WARNING') as logs:
			with self.assertRaises(InvalidAIProviderResponseError):
				tutor.generar_pregunta_entrenamiento('Proporcionalidad', 'facil')

		self.assertTrue(any('Error extrayendo JSON' in line for line in logs.output))
		self.assertFalse(any('{invalid json' in line for line in logs.output))

	def test_training_generator_rejects_provider_error_payload(self):
		tutor = TutorAI.__new__(TutorAI)
		tutor.client = Mock()
		tutor.model_name = 'test-model'
		tutor.client.models.generate_content.return_value = Mock(
			text=json.dumps({'error': 'provider internal detail'})
		)

		with self.assertRaises(InvalidAIProviderResponseError):
			tutor.generar_pregunta_entrenamiento('Proporcionalidad', 'facil')

	def test_training_generator_does_not_hide_unexpected_response_interpretation_errors(self):
		tutor = TutorAI.__new__(TutorAI)
		tutor.client = Mock()
		tutor.model_name = 'test-model'
		tutor.client.models.generate_content.return_value = Mock(text='{}')

		with patch.object(TutorAI, '_extract_json', side_effect=RuntimeError('private detail')):
			with self.assertRaisesRegex(RuntimeError, 'private detail'):
				tutor.generar_pregunta_entrenamiento('Proporcionalidad', 'facil')

	def assert_training_generation_failure(
		self,
		generation_error,
		expected_status,
		expected_code,
		session_id=None,
	):
		tutor = Mock()
		tutor.generar_pregunta_entrenamiento.side_effect = generation_error
		payload = {'debilidad': self.subarea.nombre}
		if session_id is not None:
			payload['sesion_id'] = session_id

		with patch('apps.tutor.views.TutorAI.get_instance', return_value=tutor):
			response = self.client.post(
				'/api/tutor/entrenamiento/iniciar/',
				payload,
				format='json',
			)

		self.assertEqual(response.status_code, expected_status)
		self.assertEqual(response.data['code'], expected_code)
		self.assertNotIn('private detail', str(response.data))
		tutor.validar_pregunta_entrenamiento.assert_not_called()
		self.assertEqual(PreguntaIA.objects.count(), 0)
		self.assertEqual(OpcionRespuestaIA.objects.count(), 0)
		return response

	def test_provider_failure_returns_controlled_error_without_empty_session(self):
		self.assert_training_generation_failure(
			AIProviderGenerationError('private detail'),
			503,
			'ai_provider_unavailable',
		)
		self.assertEqual(SesionEntrenamiento.objects.count(), 0)

	def test_invalid_provider_response_returns_bad_gateway_without_persistence(self):
		self.assert_training_generation_failure(
			InvalidAIProviderResponseError('private detail'),
			502,
			'ai_provider_invalid_response',
		)
		self.assertEqual(SesionEntrenamiento.objects.count(), 0)

	def test_unexpected_generation_error_returns_safe_internal_error(self):
		response = self.assert_training_generation_failure(
			RuntimeError('private detail'),
			500,
			'internal_generation_error',
		)
		self.assertNotIn('private detail', response.data['error'])
		self.assertEqual(SesionEntrenamiento.objects.count(), 0)

	def test_invalid_provider_question_schema_returns_bad_gateway(self):
		incomplete_question = {
			**self.valid_generated_question(),
			'explicacion': '',
		}
		tutor = Mock()
		tutor.generar_pregunta_entrenamiento.return_value = incomplete_question
		tutor.validar_pregunta_entrenamiento.side_effect = TutorAI.validar_pregunta_entrenamiento

		with patch('apps.tutor.views.TutorAI.get_instance', return_value=tutor):
			response = self.client.post(
				'/api/tutor/entrenamiento/iniciar/',
				{'debilidad': self.subarea.nombre},
				format='json',
			)

		self.assertEqual(response.status_code, 502)
		self.assertEqual(response.data['code'], 'ai_provider_invalid_response')
		self.assertEqual(PreguntaIA.objects.count(), 0)
		self.assertEqual(OpcionRespuestaIA.objects.count(), 0)
		self.assertEqual(SesionEntrenamiento.objects.count(), 0)

	def test_existing_session_counters_remain_unchanged_on_generation_failure(self):
		session = SesionEntrenamiento.objects.create(
			usuario=self.user,
			debilidad=self.subarea.nombre,
			area=self.area,
			preguntas_generadas=2,
			intentos_totales=5,
			aciertos_totales=3,
		)

		self.assert_training_generation_failure(
			AIProviderGenerationError('private detail'),
			503,
			'ai_provider_unavailable',
			session_id=session.id,
		)

		session.refresh_from_db()
		self.assertEqual(SesionEntrenamiento.objects.count(), 1)
		self.assertEqual(session.preguntas_generadas, 2)
		self.assertEqual(session.intentos_totales, 5)
		self.assertEqual(session.aciertos_totales, 3)

	def post_valid_training_question(self, session_id=None):
		tutor = Mock()
		tutor.generar_pregunta_entrenamiento.return_value = self.valid_generated_question()
		tutor.validar_pregunta_entrenamiento.side_effect = TutorAI.validar_pregunta_entrenamiento
		payload = {'debilidad': self.subarea.nombre}
		if session_id is not None:
			payload['sesion_id'] = session_id
		with patch('apps.tutor.views.TutorAI.get_instance', return_value=tutor):
			return self.client.post(
				'/api/tutor/entrenamiento/iniciar/',
				payload,
				format='json',
			)

	def assert_no_generated_records(self):
		self.assertEqual(PreguntaIA.objects.count(), 0)
		self.assertEqual(OpcionRespuestaIA.objects.count(), 0)

	def test_persist_question_failure_rolls_back_without_creating_session(self):
		with patch.object(
			PreguntaIA.objects,
			'create',
			side_effect=DatabaseError('private database detail'),
		):
			response = self.post_valid_training_question()

		self.assertEqual(response.status_code, 500)
		self.assertEqual(response.data['code'], 'generation_persistence_error')
		self.assertNotIn('private database detail', str(response.data))
		self.assert_no_generated_records()
		self.assertEqual(SesionEntrenamiento.objects.count(), 0)

	def test_option_persistence_failures_roll_back_question_options_and_session(self):
		original_create = OpcionRespuestaIA.objects.create

		for failing_option_number in (1, 2, 4):
			with self.subTest(failing_option_number=failing_option_number):
				create_count = 0

				def create_option_with_failure(*args, **kwargs):
					nonlocal create_count
					create_count += 1
					if create_count == failing_option_number:
						raise DatabaseError('private database detail')
					return original_create(*args, **kwargs)

				with patch.object(
					OpcionRespuestaIA.objects,
					'create',
					side_effect=create_option_with_failure,
				):
					response = self.post_valid_training_question()

				self.assertEqual(response.status_code, 500)
				self.assertEqual(response.data['code'], 'generation_persistence_error')
				self.assertNotIn('private database detail', str(response.data))
				self.assert_no_generated_records()
				self.assertEqual(SesionEntrenamiento.objects.count(), 0)

	def test_new_session_creation_failure_leaves_no_question_or_session(self):
		with patch.object(
			SesionEntrenamiento.objects,
			'create',
			side_effect=DatabaseError('private database detail'),
		):
			response = self.post_valid_training_question()

		self.assertEqual(response.status_code, 500)
		self.assertEqual(response.data['code'], 'generation_persistence_error')
		self.assert_no_generated_records()
		self.assertEqual(SesionEntrenamiento.objects.count(), 0)

	def test_new_session_counter_save_failure_rolls_back_all_records(self):
		original_save = SesionEntrenamiento.save

		def fail_counter_update(instance, *args, **kwargs):
			if kwargs.get('update_fields') == ['preguntas_generadas', 'nivel_actual']:
				raise DatabaseError('private database detail')
			return original_save(instance, *args, **kwargs)

		with patch.object(SesionEntrenamiento, 'save', new=fail_counter_update):
			response = self.post_valid_training_question()

		self.assertEqual(response.status_code, 500)
		self.assertEqual(response.data['code'], 'generation_persistence_error')
		self.assertNotIn('private database detail', str(response.data))
		self.assert_no_generated_records()
		self.assertEqual(SesionEntrenamiento.objects.count(), 0)

	def test_session_counter_save_failure_rolls_back_question_and_options(self):
		session = SesionEntrenamiento.objects.create(
			usuario=self.user,
			debilidad=self.subarea.nombre,
			area=self.area,
			preguntas_generadas=2,
			intentos_totales=5,
			aciertos_totales=3,
		)
		original_save = SesionEntrenamiento.save

		def fail_counter_update(instance, *args, **kwargs):
			if kwargs.get('update_fields') == ['preguntas_generadas', 'nivel_actual']:
				raise DatabaseError('private database detail')
			return original_save(instance, *args, **kwargs)

		with patch.object(SesionEntrenamiento, 'save', new=fail_counter_update):
			response = self.post_valid_training_question(session.id)

		self.assertEqual(response.status_code, 500)
		self.assertEqual(response.data['code'], 'generation_persistence_error')
		self.assertNotIn('private database detail', str(response.data))
		self.assert_no_generated_records()
		self.assertEqual(SesionEntrenamiento.objects.count(), 1)
		session.refresh_from_db()
		self.assertEqual(session.preguntas_generadas, 2)
		self.assertEqual(session.intentos_totales, 5)
		self.assertEqual(session.aciertos_totales, 3)

	def test_successful_generation_persists_question_options_and_new_session(self):
		response = self.post_valid_training_question()

		self.assertEqual(response.status_code, 201)
		self.assertEqual(PreguntaIA.objects.count(), 1)
		question = PreguntaIA.objects.get()
		self.assertEqual(question.opciones.count(), 4)
		self.assertEqual(SesionEntrenamiento.objects.count(), 1)
		session = SesionEntrenamiento.objects.get()
		self.assertEqual(session.preguntas_generadas, 1)
		self.assertEqual(session.nivel_actual, 'facil')
		self.assertEqual(question.sesion_id, session.id)

	def test_successful_generation_updates_existing_session_once(self):
		session = SesionEntrenamiento.objects.create(
			usuario=self.user,
			debilidad=self.subarea.nombre,
			area=self.area,
			preguntas_generadas=2,
			intentos_totales=5,
			aciertos_totales=3,
		)

		response = self.post_valid_training_question(session.id)

		self.assertEqual(response.status_code, 201)
		self.assertEqual(PreguntaIA.objects.count(), 1)
		self.assertEqual(PreguntaIA.objects.get().opciones.count(), 4)
		self.assertEqual(SesionEntrenamiento.objects.count(), 1)
		session.refresh_from_db()
		self.assertEqual(session.preguntas_generadas, 3)
		self.assertEqual(session.intentos_totales, 5)
		self.assertEqual(session.aciertos_totales, 3)

	def test_user_cannot_generate_into_another_users_session(self):
		other_user = User.objects.create_user(
			email='other-session-owner@test.com',
			password='password123',
		)
		other_session = SesionEntrenamiento.objects.create(
			usuario=other_user,
			debilidad=self.subarea.nombre,
			area=self.area,
			preguntas_generadas=4,
		)

		response = self.post_valid_training_question(other_session.id)

		self.assertEqual(response.status_code, 404)
		self.assert_no_generated_records()
		other_session.refresh_from_db()
		self.assertEqual(other_session.preguntas_generadas, 4)

	@patch('apps.tutor.views.TutorAI.get_instance')
	def test_training_hides_correct_answer_until_response(self, get_instance):
		tutor = get_instance.return_value
		tutor.generar_pregunta_entrenamiento.return_value = self.valid_generated_question()
		tutor.validar_pregunta_entrenamiento.side_effect = TutorAI.validar_pregunta_entrenamiento

		response = self.client.post(
			'/api/tutor/entrenamiento/iniciar/',
			{'debilidad': self.subarea.nombre},
			format='json'
		)

		self.assertEqual(response.status_code, 201)
		self.assertTrue(response.data['opciones'])
		self.assertNotIn('es_correcta', response.data['opciones'][0])

		question = PreguntaIA.objects.get(id=response.data['id'])
		correct_option = question.opciones.get(es_correcta=True)
		answer = self.client.post(
			'/api/tutor/entrenamiento/responder/',
			{'pregunta_ia_id': question.id, 'opcion_id': correct_option.id},
			format='json'
		)

		self.assertEqual(answer.status_code, 200)
		self.assertEqual(answer.data['opcion_correcta_id'], correct_option.id)

	@patch('apps.tutor.views.TutorAI.get_instance')
	def test_training_scaffolding_escalates_and_limits_attempts(self, get_instance):
		tutor = get_instance.return_value
		tutor.generar_pregunta_entrenamiento.return_value = self.valid_generated_question()
		tutor.validar_pregunta_entrenamiento.side_effect = TutorAI.validar_pregunta_entrenamiento
		tutor.diagnosticar_error.return_value = {'tipo_error': 'conceptual'}

		start = self.client.post(
			'/api/tutor/entrenamiento/iniciar/',
			{'debilidad': self.subarea.nombre},
			format='json'
		)
		question = PreguntaIA.objects.get(id=start.data['id'])
		wrong_option = question.opciones.filter(es_correcta=False).first()
		payload = {
			'pregunta_ia_id': question.id,
			'opcion_id': wrong_option.id,
			'sesion_id': start.data['sesion_id'],
		}

		first = self.client.post('/api/tutor/entrenamiento/responder/', payload, format='json')
		second = self.client.post('/api/tutor/entrenamiento/responder/', payload, format='json')
		third = self.client.post('/api/tutor/entrenamiento/responder/', payload, format='json')
		fourth = self.client.post('/api/tutor/entrenamiento/responder/', payload, format='json')

		self.assertEqual(first.data['nivel_feedback'], 1)
		self.assertIsNone(first.data['explicacion'])
		self.assertEqual(second.data['nivel_feedback'], 2)
		self.assertIsNone(second.data['explicacion'])
		self.assertEqual(third.data['nivel_feedback'], 3)
		self.assertTrue(third.data['explicacion'])
		self.assertEqual(third.data['intentos_restantes'], 0)
		self.assertEqual(fourth.status_code, 400)
		self.assertEqual(IntentoEntrenamiento.objects.filter(pregunta_ia=question).count(), 3)

	@patch('apps.tutor.views.TutorAI.get_instance')
	def test_invalid_generated_question_is_not_persisted(self, get_instance):
		tutor = get_instance.return_value
		tutor.generar_pregunta_entrenamiento.return_value = {
			**self.valid_generated_question(),
			'opciones': self.valid_generated_question()['opciones'][:2],
		}
		tutor.validar_pregunta_entrenamiento.side_effect = TutorAI.validar_pregunta_entrenamiento

		response = self.client.post(
			'/api/tutor/entrenamiento/iniciar/',
			{'debilidad': self.subarea.nombre},
			format='json'
		)

		self.assertEqual(response.status_code, 502)
		self.assertEqual(response.data['code'], 'ai_provider_invalid_response')
		self.assertEqual(PreguntaIA.objects.count(), 0)

	def test_official_bank_does_not_expose_correct_answers(self):
		question = Pregunta.objects.create(
			area=self.area,
			subarea=self.subarea,
			enunciado='Pregunta oficial',
			eligibility_status='eligible',
		)
		OpcionRespuesta.objects.create(pregunta=question, texto='Correcta', es_correcta=True)
		OpcionRespuesta.objects.create(pregunta=question, texto='Incorrecta', es_correcta=False)

		response = self.client.get('/api/preguntas/banco/')

		self.assertEqual(response.status_code, 200)
		self.assertNotIn('es_correcta', response.data[0]['opciones'][0])

	def test_simulacro_rejects_option_from_another_question(self):
		first = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Primera')
		second = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Segunda')
		first_option = OpcionRespuesta.objects.create(pregunta=first, texto='Primera correcta', es_correcta=True)
		second_option = OpcionRespuesta.objects.create(pregunta=second, texto='Segunda correcta', es_correcta=True)
		simulacro = Simulacro.objects.create(usuario=self.user)
		detalle = DetalleSimulacro.objects.create(simulacro=simulacro, pregunta=first)

		response = self.client.post(
			f'/api/simulacros/{simulacro.id}/finalizar/',
			{
				'respuestas': [{'pregunta_id': first.id, 'opcion_id': second_option.id}],
				'tiempo_segundos': 10,
			},
			format='json'
		)

		self.assertEqual(response.status_code, 200)
		detalle.refresh_from_db()
		self.assertIsNone(detalle.opcion_seleccionada)
		self.assertFalse(detalle.es_correcta)

	def test_simulacro_updates_real_weakness_progress(self):
		first = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Primera')
		second = Pregunta.objects.create(area=self.area, subarea=self.subarea, enunciado='Segunda')
		first_option = OpcionRespuesta.objects.create(pregunta=first, texto='Primera correcta', es_correcta=True)
		second_option = OpcionRespuesta.objects.create(pregunta=second, texto='Segunda correcta', es_correcta=True)
		wrong_option = OpcionRespuesta.objects.create(pregunta=first, texto='Primera incorrecta', es_correcta=False)
		simulacro = Simulacro.objects.create(usuario=self.user)
		DetalleSimulacro.objects.create(simulacro=simulacro, pregunta=first)
		DetalleSimulacro.objects.create(simulacro=simulacro, pregunta=second)

		response = self.client.post(
			f'/api/simulacros/{simulacro.id}/finalizar/',
			{
				'respuestas': [
					{'pregunta_id': first.id, 'opcion_id': wrong_option.id},
					{'pregunta_id': second.id, 'opcion_id': second_option.id},
				],
				'tiempo_segundos': 20,
			},
			format='json'
		)

		self.assertEqual(response.status_code, 200)
		self.progreso.refresh_from_db()
		self.assertEqual(self.progreso.intentos_totales, 2)
		self.assertEqual(self.progreso.aciertos_totales, 1)
		self.assertEqual(self.progreso.precision_reciente, 50.0)
		self.assertEqual(self.progreso.historial_recuperacion[-1]['origen'], 'simulacro')

	def test_user_without_history_does_not_receive_synthetic_weaknesses(self):
		self.progreso.delete()

		response = self.client.get('/api/tutor/debilidades/')

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.data, [])

	def test_flashcards_are_isolated_by_user_and_deletable_only_by_owner(self):
		other_user = User.objects.create_user(email='other@test.com', password='password123')
		own_card = Flashcard.objects.create(
			user=self.user,
			debilidad='Proporcionalidad',
			frente='¿Qué es una razón?',
			dorso='Una comparación entre dos cantidades.',
		)
		other_card = Flashcard.objects.create(
			user=other_user,
			debilidad='Ecuaciones',
			frente='Tarjeta privada',
			dorso='No visible para otro usuario.',
		)

		response = self.client.get('/api/tutor/flashcards/')

		self.assertEqual(response.status_code, 200)
		self.assertEqual([card['id'] for card in response.data], [own_card.id])
		self.assertEqual(response.data[0]['debilidad'], 'Proporcionalidad')

		forbidden_delete = self.client.delete(f'/api/tutor/flashcards/{other_card.id}/')
		self.assertEqual(forbidden_delete.status_code, 404)
		self.assertTrue(Flashcard.objects.filter(id=other_card.id).exists())

		own_delete = self.client.delete(f'/api/tutor/flashcards/{own_card.id}/')
		self.assertEqual(own_delete.status_code, 204)

	@patch.object(FlashcardService, 'generate_from_topics')
	def test_generating_new_weakness_flashcards_replaces_old_deck(self, generate):
		old_card = Flashcard.objects.create(
			user=self.user,
			debilidad='Tema anterior',
			frente='Tarjeta vieja',
			dorso='Contenido viejo',
		)
		generate.return_value = [
			{'frente': 'Tarjeta nueva', 'dorso': 'Contenido nuevo'},
		]
		Pregunta.objects.create(
			area=self.area,
			subarea=self.subarea,
			enunciado='Pregunta fallada',
		)
		simulacro = Simulacro.objects.create(usuario=self.user, completado=True)
		question = Pregunta.objects.get(enunciado='Pregunta fallada')
		DetalleSimulacro.objects.create(simulacro=simulacro, pregunta=question, es_correcta=False)

		response = self.client.post('/api/tutor/flashcards/debilidades/', format='json')

		self.assertEqual(response.status_code, 201)
		self.assertEqual(Flashcard.objects.filter(user=self.user).count(), 1)
		self.assertFalse(Flashcard.objects.filter(id=old_card.id).exists())
		self.assertEqual(response.data[0]['frente'], 'Tarjeta nueva')

	@patch.dict(os.environ, {'GEMINI_MODEL_ID': 'test-model', 'GEMINI_API_KEY': 'test-key'}, clear=False)
	def test_ai_provider_prefers_gemini_configuration(self):
		self.assertEqual(get_model_name(), 'test-model')

	@patch('apps.tutor.views.TutorAI.get_instance')
	def test_ai_endpoint_is_throttled(self, get_instance):
		tutor = get_instance.return_value
		tutor.diagnosticar_error.return_value = {
			'tipo_error': 'conceptual',
			'explicacion_corta': 'Explicación de prueba',
		}

		responses = [
			self.client.post(
				'/api/tutor/interaccion/',
				{
					'action': 'diagnosticar',
					'pregunta': 'Pregunta de prueba',
					'respuesta_correcta': 'A',
					'respuesta_estudiante': 'B',
				},
				format='json'
			)
			for _ in range(31)
		]

		self.assertTrue(all(response.status_code == 200 for response in responses[:30]))
		self.assertEqual(responses[-1].status_code, 429)

	def test_promotion_rejects_invalid_question_without_creating_official_content(self):
		question = PreguntaIA.objects.create(
			usuario=self.user,
			debilidad_objetivo=self.subarea.nombre,
			area=self.area,
			enunciado='Pregunta IA incompleta',
			explicacion='Explicación',
		)
		OpcionRespuestaIA.objects.create(pregunta_ia=question, texto='A', es_correcta=True)
		self.client.force_authenticate(user=self.admin)

		response = self.client.post(f'/api/tutor/preguntas-ia/{question.id}/promocionar/')

		self.assertEqual(response.status_code, 409)
		self.assertEqual(response.data['code'], 'QUESTION_NOT_ELIGIBLE')
		self.assertEqual(Pregunta.objects.filter(enunciado=question.enunciado).count(), 0)
		question.refresh_from_db()
		self.assertFalse(question.promocionada)
		self.assertEqual(question.estado_validacion, 'pendiente')

	def test_promotion_copies_order_and_marks_question(self):
		question = PreguntaIA.objects.create(
			usuario=self.user,
			debilidad_objetivo=self.subarea.nombre,
			area=self.area,
			enunciado='Pregunta IA promocionable',
			explicacion='Explicación',
		)
		for index in range(4):
			OpcionRespuestaIA.objects.create(
				pregunta_ia=question,
				texto=f'Opción {index}',
				es_correcta=index == 2,
			)
		self.client.force_authenticate(user=self.admin)
		evaluation_response = self.client.post(
			f'/api/tutor/preguntas/ai/{question.id}/evaluar/',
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
		self.assertEqual(evaluation_response.status_code, 201, evaluation_response.data)
		self.assertFalse(Pregunta.objects.filter(scope='general', enunciado=question.enunciado).exists())

		response = self.client.post(f'/api/tutor/preguntas-ia/{question.id}/promocionar/')

		self.assertEqual(response.status_code, 201, response.data)
		official = Pregunta.objects.get(id=response.data['pregunta_oficial_id'])
		self.assertEqual(list(official.opciones.values_list('orden', flat=True)), [0, 1, 2, 3])
		question.refresh_from_db()
		self.assertTrue(question.promocionada)
		self.assertEqual(question.estado_validacion, 'aprobada')
		self.assertEqual(question.eligibility_status, 'eligible')
		self.assertEqual(question.incorporacion.pregunta, official)
		self.assertEqual(PreguntaIA.objects.get(pk=question.pk).enunciado, official.enunciado)

	def test_personal_generation_rejects_exact_duplicate_without_second_persistence(self):
		first = self.post_valid_training_question()
		second = self.post_valid_training_question()

		self.assertEqual(first.status_code, 201)
		self.assertEqual(second.status_code, 409)
		self.assertEqual(second.data['code'], 'DUPLICADO_EXACTO')
		self.assertEqual(PreguntaIA.objects.count(), 1)
		self.assertEqual(OpcionRespuestaIA.objects.count(), 4)

	def test_possible_personal_duplicate_requires_review(self):
		original = self.valid_generated_question()
		self.post_valid_training_question()
		near_duplicate = {
			**original,
			'enunciado': original['enunciado'].replace('proporción', 'proporcion'),
		}
		tutor = Mock()
		tutor.generar_pregunta_entrenamiento.return_value = near_duplicate
		tutor.validar_pregunta_entrenamiento.side_effect = TutorAI.validar_pregunta_entrenamiento
		with patch('apps.tutor.views.TutorAI.get_instance', return_value=tutor):
			response = self.client.post(
				'/api/tutor/entrenamiento/iniciar/',
				{'debilidad': self.subarea.nombre},
				format='json',
			)

		self.assertEqual(response.status_code, 201)
		created = PreguntaIA.objects.exclude(content_fingerprint='').order_by('-id').first()
		self.assertEqual(created.eligibility_status, 'review')
		self.assertEqual(response.data['duplicate_status'], 'POSIBLE_DUPLICADO')
		self.assertIn('review_warning', response.data)
