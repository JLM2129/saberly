import re
import json
import logging

from apps.preguntas.models import Pregunta

from .ai_provider import create_client, get_api_key, get_model_name

logger = logging.getLogger(__name__)


class AIProviderGenerationError(Exception):
    """The configured AI provider could not generate a response."""


class InvalidAIProviderResponseError(Exception):
    """The AI provider returned an unusable response."""


class TutorAI:
    _instance = None

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        self.api_key = get_api_key()
        self.client = None
        if self.api_key:
            self.client = create_client()
        
        # Powering the soul of Saberly with Gemma 4
        self.model_name = get_model_name()

    def _ensure_client(self):
        if not self.client:
            self.api_key = get_api_key()
            if self.api_key:
                self.client = create_client()
            else:
                raise ValueError("API KEY de GenAI no encontrada en el archivo .env")

    def _extract_json(self, content):
        try:
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0].strip()
            elif "```" in content:
                content = content.split("```")[1].split("```")[0].strip()
            return json.loads(content)
        except Exception as e:
            # El contenido crudo del proveedor no se registra para no exponer datos en logs.
            logger.warning("Error extrayendo JSON de la respuesta del proveedor: %s", e)
            return {"error": "No se pudo parsear el JSON", "raw": content}

    # 1. Diagnóstico de error
    def diagnosticar_error(self, pregunta, respuesta_correcta, respuesta_estudiante):
        self._ensure_client()
        prompt = f"""Eres un analista pedagógico experto en el examen ICFES en Colombia.

Tu tarea NO es explicar la respuesta, sino identificar el tipo de error del estudiante.

Pregunta:
{pregunta}

Respuesta correcta:
{respuesta_correcta}

Respuesta del estudiante:
{respuesta_estudiante}

Clasifica el error en UNA de estas categorías:
- conceptual (no entiende el concepto)
- procedimental (sabe el concepto pero aplica mal)
- lectura (interpretó mal el enunciado)
- descuido (error simple o distracción)

Responde SOLO en formato JSON:
{{
  "tipo_error": "...",
  "explicacion_corta": "..."
}}"""
        response = self.client.models.generate_content(model=self.model_name, contents=prompt)
        return self._extract_json(response.text.strip())

    # 2. Sistema de pistas (Nivel 1)
    def generar_pista(self, tipo_error, pregunta):
        self._ensure_client()
        prompt = f"""Eres un tutor socrático para estudiantes colombianos que se preparan para el ICFES.

El estudiante cometió este tipo de error:
{tipo_error}

Pregunta:
{pregunta}

NO des la respuesta.

Da una pista breve que ayude al estudiante a pensar mejor.
Usa lenguaje simple y cercano.

Máximo 2 líneas."""
        response = self.client.models.generate_content(model=self.model_name, contents=prompt)
        return response.text.strip()

    # 3. Ejemplo guiado (Nivel 2)
    def generar_ejemplo(self, tipo_error, pregunta):
        self._ensure_client()
        prompt = f"""Eres un profesor experto para estudiantes en Colombia.

El estudiante cometió este tipo de error:
{tipo_error}

En esta pregunta:
{pregunta}

Genera un ejemplo o analogía similar al problema, pero más sencillo, para corregir ese tipo de error.

Incluye:
1. Ejemplo
2. Resolución paso a paso

No menciones la respuesta original."""
        response = self.client.models.generate_content(model=self.model_name, contents=prompt)
        return response.text.strip()

    # 4. Explicación final (Nivel 3)
    def generar_explicacion_final(self, tipo_error, pregunta, respuesta_estudiante, respuesta_correcta):
        self._ensure_client()
        prompt = f"""Eres un profesor experto para jóvenes en Colombia.

Responde SOLO en español.

Explica de forma clara y corta por qué la respuesta está mal.

Usa este formato:

1. Error del estudiante:
2. Explicación sencilla:
3. Respuesta correcta:

Tipo de error:
{tipo_error}

Pregunta:
{pregunta}

Respuesta del estudiante:
{respuesta_estudiante}

Respuesta correcta:
{respuesta_correcta}

Reglas:
- Usa lenguaje simple
- Máximo 5 líneas
- No uses inglés
- No agregues contenido extra"""
        response = self.client.models.generate_content(model=self.model_name, contents=prompt)
        return response.text.strip()

    # 5. Perfil cognitivo (MEMORIA DEL USUARIO)
    def generar_perfil_cognitivo(self, historial_errores):
        self._ensure_client()
        prompt = f"""Eres un psicopedagogo especializado en aprendizaje.

Analiza este historial de errores de un estudiante:

{historial_errores}

Identifica:
- principales debilidades
- patrones de error
- estilo de aprendizaje

Responde SOLO en JSON:

{{
  "debilidades": ["..."],
  "patrones": ["..."],
  "estilo": "..."
}}"""
        response = self.client.models.generate_content(model=self.model_name, contents=prompt)
        return self._extract_json(response.text.strip())

    # 6. Flashcards inteligentes
    def generar_flashcard_inteligente(self, tipo_error, tema):
        self._ensure_client()
        prompt = f"""Eres un experto en aprendizaje activo para el ICFES.

Genera una flashcard basada en este error:

Tipo de error:
{tipo_error}

Tema:
{tema}

Responde en formato:

{{
  "concepto_clave": "...",
  "error_comun": "...",
  "regla_de_oro": "...",
  "ejemplo": "..."
}}"""
        response = self.client.models.generate_content(model=self.model_name, contents=prompt)
        return self._extract_json(response.text.strip())

    # 7. Intervención personalizada
    def intervencion_personalizada(self, perfil_cognitivo, tipo_error, pregunta):
        self._ensure_client()
        prompt = f"""Eres un tutor inteligente del ICFES.

Perfil del estudiante:
{perfil_cognitivo}

Error actual:
{tipo_error}

Pregunta:
{pregunta}

Adapta la explicación según:
- sus debilidades
- su estilo de aprendizaje

Reglas:
- lenguaje simple
- máximo 4 líneas
- enfocado en mejorar su debilidad principal"""
        response = self.client.models.generate_content(model=self.model_name, contents=prompt)
        return response.text.strip()

    # LEGACY / SIMPLE EXPLANATION
    def generate_explanation(self, question_text, user_answer, correct_answer):
        self._ensure_client()
        prompt = f"""Eres el Tutor IA de Saberly. Ayudas a estudiantes con el ICFES.
        Contexto:
        Pregunta: '{question_text}'
        Respuesta estudiante: '{user_answer}'
        Respuesta correcta: '{correct_answer}'
        
        Reglas: Explica el concepto, sé motivador, no des la respuesta directa si falló."""
        try:
            response = self.client.models.generate_content(
                model=self.model_name,
                contents=prompt
            )
            return response.text.strip()
        except Exception as e:
            print(f"Error llamando a Google GenAI (Gemma 4): {str(e)}")
            raise e

    def generar_pregunta_entrenamiento(self, debilidad, dificultad, tipo_error_frecuente=None):
        """
        Genera una pregunta de opción múltiple adaptativa e inteligente con su respectiva pista,
        ejemplo similar resuelto y explicación detallada, utilizando Gemma 4.
        """
        try:
            self._ensure_client()
        except Exception as exc:
            raise AIProviderGenerationError(
                'No fue posible inicializar el proveedor de IA.'
            ) from exc
        
        tipo_error_context = ""
        if tipo_error_frecuente:
            tipo_error_context = f"El estudiante suele cometer errores de tipo '{tipo_error_frecuente}'. Diseña los distractores (opciones incorrectas) para abordar este error común."

        prompt = f"""Eres un tutor pedagógico de alto nivel especializado en las pruebas del estado ICFES de Colombia y experto en el modelo Gemma 4.
Genera un ejercicio interactivo adaptado para entrenar la debilidad del estudiante: '{debilidad}'.
La dificultad de la pregunta debe ser: '{dificultad}'.
{tipo_error_context}

Usa el formato oficial de preguntas del ICFES de selección múltiple con única respuesta (4 opciones: una correcta y tres distractores plausibles).
Genera también las tres fases del andamiaje (scaffolding) de aprendizaje:
1. Pista (Nivel 1): Una pista corta, socrática y motivadora en español que guíe al estudiante sin darle la respuesta. (Máximo 2 líneas).
2. Ejemplo Guiado (Nivel 2): Un ejercicio similar resuelto paso a paso (enunciado más simple, resolución y resultado) para corregir el tipo de error.
3. Explicación Completa (Nivel 3): La explicación detallada y clara de por qué la opción correcta es la adecuada y por qué las otras fallan.

Devuelve únicamente un objeto JSON con la siguiente estructura (no agregues texto fuera del JSON, usa markdown limpio para las fórmulas si es necesario):
{{
  "enunciado": "Enunciado completo de la pregunta contextualizado al estilo ICFES...",
  "dificultad": "{dificultad}",
  "opciones": [
    {{"texto": "Texto de la opción correcta...", "es_correcta": true}},
    {{"texto": "Texto de distractor plausible 1...", "es_correcta": false}},
    {{"texto": "Texto de distractor plausible 2...", "es_correcta": false}},
    {{"texto": "Texto de distractor plausible 3...", "es_correcta": false}}
  ],
  "pista": "Texto de la pista socrática...",
  "ejemplo": "### Problema Similar\\n...\\n### Solución paso a paso\\n...",
  "explicacion": "Explicación detallada..."
}}"""

        try:
            response = self.client.models.generate_content(
                model=self.model_name,
                contents=prompt
            )
        except Exception as exc:
            raise AIProviderGenerationError(
                'El proveedor de IA no pudo generar la pregunta.'
            ) from exc

        try:
            response_text = response.text
        except AttributeError as exc:
            raise InvalidAIProviderResponseError(
                'La respuesta del proveedor no contiene texto.'
            ) from exc

        if not isinstance(response_text, str) or not response_text.strip():
            raise InvalidAIProviderResponseError(
                'La respuesta del proveedor está vacía o no es textual.'
            )

        datos = self._extract_json(response_text.strip())
        if not isinstance(datos, dict) or 'error' in datos:
            raise InvalidAIProviderResponseError(
                'La respuesta del proveedor no contiene un objeto JSON válido.'
            )
        return datos

    @staticmethod
    def validar_pregunta_entrenamiento(datos):
        if not isinstance(datos, dict):
            raise ValueError("La IA no devolvió un objeto JSON válido")

        required_text = ['enunciado', 'pista', 'ejemplo', 'explicacion']
        if any(
            not isinstance(datos.get(field), str) or not datos[field].strip()
            for field in required_text
        ):
            raise ValueError("La pregunta IA no contiene todos los textos requeridos")

        allowed_difficulties = {
            value for value, _ in Pregunta.DIFICULTAD_CHOICES
        }
        dificultad = datos.get('dificultad')
        if not isinstance(dificultad, str) or dificultad not in allowed_difficulties:
            raise ValueError("La pregunta IA debe tener una dificultad válida")

        opciones = datos.get('opciones')
        if not isinstance(opciones, list) or len(opciones) != 4:
            raise ValueError("La pregunta IA debe contener exactamente cuatro opciones")

        normalized_texts = []
        correct_count = 0
        for opcion in opciones:
            if not isinstance(opcion, dict):
                raise ValueError("Cada opción IA debe ser un objeto")
            if 'es_correcta' not in opcion or type(opcion['es_correcta']) is not bool:
                raise ValueError("Cada opción IA debe indicar es_correcta como booleano")

            texto = opcion.get('texto')
            if not isinstance(texto, str) or not texto.strip():
                raise ValueError("Cada opción IA debe tener un texto no vacío")

            normalized_text = ' '.join(texto.split()).casefold()
            if normalized_text in normalized_texts:
                raise ValueError("Las opciones IA no pueden estar duplicadas")
            normalized_texts.append(normalized_text)

            if opcion['es_correcta']:
                correct_count += 1

        if correct_count != 1:
            raise ValueError("La pregunta IA debe tener exactamente una respuesta correcta")

        return datos
