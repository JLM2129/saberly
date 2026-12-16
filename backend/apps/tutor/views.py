from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from apps.preguntas.models import (
    Pregunta,
    OpcionRespuesta,
    Flashcard,
    PreguntaIA,
    OpcionRespuestaIA,
    ProgresoDebilidad,
    SesionEntrenamiento,
    IntentoEntrenamiento,
    Area,
    SubArea,
)
from apps.preguntas.serializers import (
    PreguntaIASerializer,
    PreguntaIABlindSerializer,
    ProgresoDebilidadSerializer,
    FlashcardSerializer,
)
from apps.preguntas.services.question_lifecycle import (
    content_fingerprint,
    create_review_evaluation,
    eligibility_failure,
    evaluation_content_digest,
    find_question_duplicate,
    latest_current_approved_evaluation,
    accessible_official_questions,
    validate_basic_question,
)
from apps.preguntas.models import EvaluacionPreguntaIA, IncorporacionPreguntaIA, RegistroAuditoriaPregunta
from apps.users.models import InstitutionMembership
from apps.estadisticas.permissions import IsSaberlyAdmin
from apps.simulacros.models import DetalleSimulacro
from django.db.models import Count
from django.db import IntegrityError, transaction
from django.core.exceptions import ValidationError
from django.utils import timezone
from .ai_service import (
    AIProviderGenerationError,
    InvalidAIProviderResponseError,
    TutorAI,
)
from .flashcard_service import FlashcardService
from .throttles import TutorAIThrottle
import logging

logger = logging.getLogger(__name__)

class ExplicarPreguntaView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [TutorAIThrottle]
    throttle_scope = 'ai'

    def post(self, request):
        question_id = request.data.get('question_id')
        user_answer = request.data.get('user_answer')
        correct_answer = request.data.get('correct_answer')
        question_text_manual = request.data.get('question_text') # Optional if passing full object

        if not question_id and not question_text_manual:
            return Response({"error": "Falta el ID o el texto de la pregunta"}, status=status.HTTP_400_BAD_REQUEST)

        # Get question text
        question_text = question_text_manual
        if not question_text and question_id:
            try:
                pregunta = accessible_official_questions(request.user).get(id=question_id)
                question_text = pregunta.enunciado
                # Also try to get correct answer if not provided
                if not correct_answer:
                    correct_opt = pregunta.opciones.filter(es_correcta=True).first()
                    if correct_opt:
                        correct_answer = correct_opt.texto
            except Pregunta.DoesNotExist:
                return Response({"error": "Pregunta no encontrada"}, status=status.HTTP_404_NOT_FOUND)

        try:
            # Try to use Gemma AI
            tutor_ai = TutorAI.get_instance()
            explanation = tutor_ai.generate_explanation(
                question_text=question_text,
                user_answer=user_answer,
                correct_answer=correct_answer
            )
        except Exception as e:
            logger.error(f"Error en Tutor AI: {str(e)}")
            # Fallback to hardcoded logic if AI fails (OOM, missing model, etc.)
            is_correct = user_answer == correct_answer
            mood_emoji = "✅" if is_correct else "💡"
            title = "¡Excelente razonamiento!" if is_correct else "Analicemos por qué otra opción es mejor"
            
            explanation = f"{mood_emoji} **{title}** (Modo Fallback)\n\n"
            if is_correct:
                explanation += f"Has seleccionado correctamente: *'{user_answer}'*.\n\n"
                explanation += "Esta respuesta es la correcta porque impacta directamente en la lógica del problema planteado."
            else:
                explanation += f"Tu respuesta fue: *'{user_answer}'*.\n"
                explanation += f"La respuesta correcta es: **'{correct_answer}'**.\n\n"
                explanation += "En esta pregunta, el punto clave era identificar la relación entre las variables presentadas."
            
            explanation += "\n\n**Nota:** El tutor avanzado está temporalmente fuera de línea, pero aquí tienes una guía rápida."

        return Response({
            "explanation": explanation
        })

class GenerateFlashcardsView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [TutorAIThrottle]
    throttle_scope = 'ai'

    def post(self, request):
        question_id = request.data.get('question_id')
        user_answer = request.data.get('user_answer', "Respuesta incorrecta")

        if not question_id:
            return Response({"error": "Falta el ID de la pregunta"}, status=status.HTTP_400_BAD_REQUEST)

        try:
                pregunta = accessible_official_questions(request.user).get(id=question_id)
        except Pregunta.DoesNotExist:
            return Response({"error": "Pregunta no encontrada"}, status=status.HTTP_404_NOT_FOUND)

        # Generate using Gemma
        try:
            flashcards_data = FlashcardService.generate_flashcards(
                pregunta_texto=pregunta.enunciado,
                error_usuario=user_answer
            )
            
            # Save to DB
            created_flashcards = []
            for item in flashcards_data:
                flashcard = Flashcard.objects.create(
                    user=request.user,
                    pregunta_relacionada=pregunta,
                    debilidad=pregunta.subarea.nombre if pregunta.subarea else pregunta.area.nombre,
                    frente=item.get('frente', ''),
                    dorso=item.get('dorso', '')
                )
                created_flashcards.append(FlashcardSerializer(flashcard).data)
                
            return Response(created_flashcards, status=status.HTTP_201_CREATED)
            
        except Exception as e:
            logger.error(f"Error generando flashcards: {str(e)}")
            return Response({"error": "No se pudieron generar las flashcards"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
class GenerateWeaknessFlashcardsView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [TutorAIThrottle]
    throttle_scope = 'ai'

    def post(self, request):
        # 1. Obtener debilidades del usuario
        # Analizamos los últimos detalles de simulacros donde falló
        fallos = DetalleSimulacro.objects.filter(
            simulacro__usuario=request.user,
            es_correcta=False
        ).values('pregunta__area__nombre').annotate(
            total_fallos=Count('id')
        ).order_by('-total_fallos')[:5]

        if not fallos:
            return Response({"error": "No hay suficientes fallos registrados para analizar debilidades."}, status=status.HTTP_404_NOT_FOUND)

        topics_data = [
            {'area': f['pregunta__area__nombre'], 'errors': f['total_fallos']} 
            for f in fallos
        ]

        # 2. Generar con Gemma
        try:
            flashcards_json = FlashcardService.generate_from_topics(topics_data)
            
            # Reemplazar el mazo completo solo después de generar el nuevo.
            with transaction.atomic():
                Flashcard.objects.filter(user=request.user).delete()
                created_objects = []
                for index, item in enumerate(flashcards_json):
                    flashcard = Flashcard.objects.create(
                        user=request.user,
                        debilidad=topics_data[index % len(topics_data)]['area'],
                        frente=item.get('frente', ''),
                        dorso=item.get('dorso', '')
                    )
                    created_objects.append(FlashcardSerializer(flashcard).data)

            return Response(created_objects, status=status.HTTP_201_CREATED)

        except Exception as e:
            logger.error(f"Error en GenerateWeaknessFlashcardsView: {str(e)}")
            return Response({"error": "No se pudieron generar las flashcards de debilidades"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class FlashcardListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        flashcards = Flashcard.objects.filter(user=request.user).select_related('pregunta_relacionada')[:100]
        return Response(FlashcardSerializer(flashcards, many=True).data)


class FlashcardDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        deleted, _ = Flashcard.objects.filter(pk=pk, user=request.user).delete()
        if not deleted:
            return Response({"error": "Flashcard no encontrada"}, status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)

class InteraccionTutorView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [TutorAIThrottle]
    throttle_scope = 'ai'

    def post(self, request):
        action = request.data.get('action') # diagnosticar, pista, ejemplo, explicacion, perfil, flashcard, personalizacion
        
        tutor_ai = TutorAI.get_instance()
        
        try:
            if action == 'diagnosticar':
                pregunta = request.data.get('pregunta')
                correcta = request.data.get('respuesta_correcta')
                estudiante = request.data.get('respuesta_estudiante')
                res = tutor_ai.diagnosticar_error(pregunta, correcta, estudiante)
                return Response(res)
                
            elif action == 'pista':
                tipo_error = request.data.get('tipo_error')
                pregunta = request.data.get('pregunta')
                res = tutor_ai.generar_pista(tipo_error, pregunta)
                return Response({"pista": res})
                
            elif action == 'ejemplo':
                tipo_error = request.data.get('tipo_error')
                pregunta = request.data.get('pregunta')
                res = tutor_ai.generar_ejemplo(tipo_error, pregunta)
                return Response({"ejemplo": res})
                
            elif action == 'explicacion':
                tipo_error = request.data.get('tipo_error')
                pregunta = request.data.get('pregunta')
                estudiante = request.data.get('respuesta_estudiante')
                correcta = request.data.get('respuesta_correcta')
                res = tutor_ai.generar_explicacion_final(tipo_error, pregunta, estudiante, correcta)
                return Response({"explicacion": res})
                
            elif action == 'perfil':
                historial = request.data.get('historial_errores')
                res = tutor_ai.generar_perfil_cognitivo(historial)
                return Response(res)
                
            elif action == 'flashcard':
                tipo_error = request.data.get('tipo_error')
                tema = request.data.get('tema')
                res = tutor_ai.generar_flashcard_inteligente(tipo_error, tema)
                return Response(res)
                
            elif action == 'personalizacion':
                perfil = request.data.get('perfil_cognitivo')
                tipo_error = request.data.get('tipo_error')
                pregunta = request.data.get('pregunta')
                res = tutor_ai.intervencion_personalizada(perfil, tipo_error, pregunta)
                return Response({"intervencion": res})
                
            else:
                return Response({"error": "Acción no válida"}, status=status.HTTP_400_BAD_REQUEST)
                
        except Exception as e:
            logger.error(f"Error en InteraccionTutorView ({action}): {str(e)}")
            return Response({"error": "Hubo un problema con la IA del tutor"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ObtenerDebilidadesView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        usuario = request.user

        # 1. PRIORIDAD: fallos por subárea en simulacros online (DetalleSimulacro en BD)
        fallos_subarea = DetalleSimulacro.objects.filter(
            simulacro__usuario=usuario,
            es_correcta=False
        ).exclude(pregunta__subarea=None).values(
            'pregunta__subarea__nombre',
            'pregunta__area'
        ).annotate(
            total_fallos=Count('id')
        ).order_by('-total_fallos')

        debilidades_detectadas = []
        for f in fallos_subarea:
            nombre_subarea = f['pregunta__subarea__nombre']
            area_id = f['pregunta__area']
            progreso, _ = ProgresoDebilidad.objects.get_or_create(
                usuario=usuario,
                debilidad=nombre_subarea,
                defaults={'area_id': area_id}
            )
            debilidades_detectadas.append(progreso)

        # 2. FALLBACK: si no hay fallos por subárea, intentar por área general
        #    (cubre el caso de simulacros cuyos detalles no tienen subárea asignada)
        if not debilidades_detectadas:
            fallos_area = DetalleSimulacro.objects.filter(
                simulacro__usuario=usuario,
                es_correcta=False
            ).values(
                'pregunta__area',
                'pregunta__area__nombre'
            ).annotate(
                total_fallos=Count('id')
            ).order_by('-total_fallos')

            for f in fallos_area:
                area_id = f['pregunta__area']
                area_nombre = f['pregunta__area__nombre']
                if area_id and area_nombre:
                    progreso, _ = ProgresoDebilidad.objects.get_or_create(
                        usuario=usuario,
                        debilidad=area_nombre,
                        defaults={'area_id': area_id}
                    )
                    debilidades_detectadas.append(progreso)

        # Devolver todos los progresos de debilidades registradas para este usuario
        progresos = ProgresoDebilidad.objects.filter(
            usuario=usuario
        ).select_related('area').order_by('-intentos_totales', 'debilidad')
        serializer = ProgresoDebilidadSerializer(progresos, many=True)
        return Response(serializer.data)


class IniciarEntrenamientoView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [TutorAIThrottle]
    throttle_scope = 'ai'

    def post(self, request):
        debilidad_nombre = request.data.get('debilidad')
        if not debilidad_nombre:
            return Response({"error": "Debe proporcionar el nombre de la debilidad"}, status=status.HTTP_400_BAD_REQUEST)
            
        usuario = request.user
        
        # Buscar el progreso de esta debilidad
        progreso = ProgresoDebilidad.objects.filter(usuario=usuario, debilidad=debilidad_nombre).first()
        if not progreso:
            return Response({"error": "La debilidad no está registrada en tu historial"}, status=status.HTTP_404_NOT_FOUND)

        session_id = request.data.get('sesion_id')
        if session_id:
            sesion = SesionEntrenamiento.objects.filter(
                id=session_id,
                usuario=usuario,
                debilidad=debilidad_nombre,
                estado='activa',
            ).first()
            if not sesion:
                return Response({"error": "La sesión de entrenamiento no existe o ya terminó"}, status=status.HTTP_404_NOT_FOUND)
        else:
            sesion = None
            
        # Determinar dificultad en base a su nivel de precisión
        precision = progreso.precision_reciente
        if progreso.intentos_totales < 3:
            dificultad = 'facil'
        elif precision >= 80.0:
            dificultad = 'dificil'
        elif precision >= 55.0:
            dificultad = 'media'
        else:
            dificultad = 'facil'
            
        # Analizar si tiene un tipo de error recurrente en sus últimos fallos
        tipo_error_frecuente = None
        errores = [intento.get('tipo_error') for intento in progreso.historial_recuperacion if intento and intento.get('es_correcta') == False and intento.get('tipo_error')]
        if errores:
            tipo_error_frecuente = max(set(errores), key=errores.count)
            
        # Usar TutorAI con Gemma 4 para generar la pregunta interactiva adaptada
        try:
            tutor_ai = TutorAI.get_instance()
            datos_generados = tutor_ai.generar_pregunta_entrenamiento(
                debilidad=debilidad_nombre,
                dificultad=dificultad,
                tipo_error_frecuente=tipo_error_frecuente
            )
        except AIProviderGenerationError:
            return Response(
                {
                    "error": "No se pudo conectar con el servicio de generación. Inténtalo de nuevo.",
                    "code": "ai_provider_unavailable",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except InvalidAIProviderResponseError:
            return Response(
                {
                    "error": "El servicio de generación devolvió una respuesta inválida. Inténtalo de nuevo.",
                    "code": "ai_provider_invalid_response",
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )
        except Exception:
            logger.exception("Error inesperado durante la generación del ejercicio")
            return Response(
                {
                    "error": "Ocurrió un error interno al generar el ejercicio.",
                    "code": "internal_generation_error",
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        try:
            datos_pregunta = tutor_ai.validar_pregunta_entrenamiento(datos_generados)
        except ValueError:
            return Response(
                {
                    "error": "El servicio de generación devolvió una pregunta incompleta o inválida.",
                    "code": "ai_provider_invalid_response",
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        duplicate = find_question_duplicate(
            datos_pregunta,
            scope='personal',
            owner_id=usuario.pk,
        )
        if duplicate['code'] == 'DUPLICADO_EXACTO':
            return Response(
                {'error': 'Ya existe una pregunta equivalente en tu banco personal.', 'code': 'DUPLICADO_EXACTO'},
                status=status.HTTP_409_CONFLICT,
            )
        duplicate_review_required = duplicate['code'] == 'POSIBLE_DUPLICADO'
        generated_fingerprint = content_fingerprint(datos_pregunta)

        session_not_available = False
        try:
            with transaction.atomic():
                if sesion is None:
                    sesion = SesionEntrenamiento.objects.create(
                        usuario=usuario,
                        debilidad=debilidad_nombre,
                        area=progreso.area,
                        nivel_inicial='facil',
                        nivel_actual='facil',
                    )
                else:
                    sesion = SesionEntrenamiento.objects.select_for_update().filter(
                        id=sesion.id,
                        usuario=usuario,
                        debilidad=debilidad_nombre,
                        estado='activa',
                    ).first()
                    if sesion is None:
                        session_not_available = True

                if not session_not_available:
                    pregunta_ia = PreguntaIA.objects.create(
                        usuario=usuario,
                        sesion=sesion,
                        debilidad_objetivo=debilidad_nombre,
                        area=progreso.area,
                        enunciado=datos_pregunta['enunciado'],
                        dificultad=datos_pregunta['dificultad'],
                        pista=datos_pregunta['pista'],
                        ejemplo=datos_pregunta['ejemplo'],
                        explicacion=datos_pregunta['explicacion'],
                        eligibility_status='review' if duplicate_review_required else 'pending',
                        content_fingerprint=generated_fingerprint,
                    )

                    for opt in datos_pregunta['opciones']:
                        OpcionRespuestaIA.objects.create(
                            pregunta_ia=pregunta_ia,
                            texto=opt['texto'],
                            es_correcta=opt['es_correcta'],
                        )

                    pregunta_ia.content_fingerprint = content_fingerprint(pregunta_ia)
                    pregunta_ia.save(update_fields=['content_fingerprint', 'eligibility_status'])

                    sesion.preguntas_generadas += 1
                    sesion.nivel_actual = dificultad
                    sesion.save(update_fields=['preguntas_generadas', 'nivel_actual'])

                    serializer = PreguntaIABlindSerializer(pregunta_ia)
                    response_data = dict(serializer.data)
                    if duplicate_review_required:
                        response_data['duplicate_status'] = 'POSIBLE_DUPLICADO'
                        response_data['review_warning'] = 'Posible pregunta repetida; requiere revisión antes de optar al banco general.'
                    response_data.update({
                        'sesion_id': sesion.id,
                        'intentos_maximos': 3,
                    })
        except IntegrityError:
            if PreguntaIA.objects.filter(
                usuario=usuario,
                content_fingerprint=generated_fingerprint,
            ).exists():
                return Response(
                    {'error': 'Ya existe una pregunta equivalente en tu banco personal.', 'code': 'DUPLICADO_EXACTO'},
                    status=status.HTTP_409_CONFLICT,
                )
            logger.exception("Error de integridad persistiendo pregunta de entrenamiento")
            return Response(
                {
                    "error": "No se pudo guardar el ejercicio. Inténtalo de nuevo.",
                    "code": "generation_persistence_error",
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception:
            logger.exception("Error persistiendo pregunta de entrenamiento")
            return Response(
                {
                    "error": "No se pudo guardar el ejercicio. Inténtalo de nuevo.",
                    "code": "generation_persistence_error",
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        if session_not_available:
            return Response(
                {"error": "La sesión de entrenamiento ya no está disponible"},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(response_data, status=status.HTTP_201_CREATED)


class ResponderEntrenamientoView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [TutorAIThrottle]
    throttle_scope = 'ai'

    def post(self, request):
        pregunta_ia_id = request.data.get('pregunta_ia_id')
        opcion_id = request.data.get('opcion_id')
        
        if not pregunta_ia_id or not opcion_id:
            return Response({"error": "Falta pregunta_ia_id u opcion_id"}, status=status.HTTP_400_BAD_REQUEST)
            
        try:
            pregunta_ia = PreguntaIA.objects.get(id=pregunta_ia_id, usuario=request.user)
            opcion = OpcionRespuestaIA.objects.get(id=opcion_id, pregunta_ia=pregunta_ia)
        except (PreguntaIA.DoesNotExist, OpcionRespuestaIA.DoesNotExist):
            return Response({"error": "Pregunta u opción no encontrada"}, status=status.HTTP_404_NOT_FOUND)

        sesion = pregunta_ia.sesion
        session_id = request.data.get('sesion_id')
        if session_id and (not sesion or str(sesion.id) != str(session_id)):
            return Response({"error": "La pregunta no pertenece a esta sesión"}, status=status.HTTP_400_BAD_REQUEST)
        if not sesion:
            return Response({"error": "La pregunta no está asociada a una sesión"}, status=status.HTTP_400_BAD_REQUEST)

        intentos_previos = IntentoEntrenamiento.objects.filter(pregunta_ia=pregunta_ia).count()
        if intentos_previos >= 3:
            return Response({"error": "Se alcanzó el máximo de tres intentos para esta pregunta"}, status=status.HTTP_400_BAD_REQUEST)
        numero_intento = intentos_previos + 1
            
        es_correcta = opcion.es_correcta
        explicacion_mostrada = es_correcta or numero_intento >= 3

        intento = IntentoEntrenamiento.objects.create(
            sesion=sesion,
            pregunta_ia=pregunta_ia,
            opcion_seleccionada=opcion,
            numero_intento=numero_intento,
            es_correcta=es_correcta,
            pista_utilizada=bool(request.data.get('pista_utilizada', False)),
            ejemplo_utilizado=bool(request.data.get('ejemplo_utilizado', False)),
            explicacion_mostrada=explicacion_mostrada,
            tiempo_respuesta_ms=request.data.get('tiempo_respuesta_ms'),
        )

        sesion.intentos_totales += 1
        if es_correcta:
            sesion.aciertos_totales += 1
        sesion.save(update_fields=['intentos_totales', 'aciertos_totales'])
        
        # 1. Actualizar PreguntaIA stats
        pregunta_ia.veces_respondida += 1
        if es_correcta:
            pregunta_ia.veces_correcta += 1
        pregunta_ia.tasa_exito = (pregunta_ia.veces_correcta / pregunta_ia.veces_respondida) * 100.0
        pregunta_ia.save()
        
        # 2. Actualizar ProgresoDebilidad
        progreso = ProgresoDebilidad.objects.filter(usuario=request.user, debilidad=pregunta_ia.debilidad_objetivo).first()
        if progreso:
            progreso.registrar_intento(
                es_correcta=es_correcta,
                dificultad=pregunta_ia.dificultad,
                tipo_error=None,
            )

        from apps.student_model.services import StudentModelService
        try:
            StudentModelService.record_training_attempt(intento)
        except Exception:
            logger.exception('No se pudo registrar la observación del intento de entrenamiento %s', intento.pk)
            
        # Determinar microvictoria motivacional
        microvictoria = None
        if es_correcta:
            if progreso and progreso.microvictorias == 1:
                microvictoria = "¡Primer paso hacia el dominio! Has superado tu primer ejercicio de esta debilidad. 🎉"
            elif progreso and progreso.nivel_actual == 'alto':
                microvictoria = "¡Maestría Alcanzada! Has subido el nivel de esta debilidad a Alto. ¡Increíble! 🌟"
            else:
                microvictoria = "¡Excelente respuesta! Tu cerebro está asimilando el concepto correctamente. 🧠"
                
        # Respuesta pedagógica progresiva (Scaffolding)
        response_data = {
            "es_correcta": es_correcta,
            "explicacion": pregunta_ia.explicacion if explicacion_mostrada else None,
            "microvictoria": microvictoria,
            "intento_numero": numero_intento,
            "intentos_restantes": 3 - numero_intento,
            "nivel_feedback": 3 if explicacion_mostrada else numero_intento,
        }

        opcion_correcta = pregunta_ia.opciones.filter(es_correcta=True).first()
        response_data["opcion_correcta_id"] = opcion_correcta.id if opcion_correcta else None
        
        if not es_correcta:
            response_data["pista"] = pregunta_ia.pista
            response_data["ejemplo"] = pregunta_ia.ejemplo
            
        return Response(response_data)


class PromocionarPreguntaIAView(APIView):
    permission_classes = [IsAuthenticated, IsSaberlyAdmin]

    def post(self, request, pk):
        return _promote_source(PreguntaIA, pk, source_type='ai', actor=request.user)


def _promote_source(source_model, pk, source_type, actor):
    if source_model is PreguntaIA:
        source_queryset = PreguntaIA.objects.select_for_update().prefetch_related('opciones')
        source_label = 'Pregunta IA'
    else:
        source_queryset = Pregunta.objects.select_for_update().prefetch_related('opciones')
        source_label = 'Pregunta institucional'

    with transaction.atomic():
        source = source_queryset.filter(pk=pk).first()
        if source is None:
            return Response({'error': f'{source_label} no encontrada'}, status=status.HTTP_404_NOT_FOUND)
        if source_model is Pregunta and source_type == 'institutional' and source.scope != 'institutional':
            return Response({'error': 'Solo se pueden promover preguntas institucionales'}, status=status.HTTP_400_BAD_REQUEST)
        if source_model is Pregunta and source_type == 'imported' and not (
            source.scope == 'general'
            and not source.active
            and source.eligibility_status == 'eligible'
        ):
            return Response({'error': 'La pregunta no es una candidata de importación pendiente.'}, status=status.HTTP_400_BAD_REQUEST)
        if source_model is PreguntaIA and source.promocionada:
            return Response({'error': 'Esta pregunta ya ha sido promocionada'}, status=status.HTTP_400_BAD_REQUEST)
        if source_model is Pregunta and IncorporacionPreguntaIA.objects.filter(pregunta_origen=source).exists():
            return Response({'error': 'Esta pregunta ya fue incorporada al banco general.'}, status=status.HTTP_400_BAD_REQUEST)

        failure = eligibility_failure(source)
        if failure:
            return Response(
                {'error': 'La pregunta no cumple el contrato vigente de elegibilidad.', 'code': failure},
                status=status.HTTP_409_CONFLICT,
            )
        latest_evaluation = latest_current_approved_evaluation(source)
        if latest_evaluation is None:
            return Response(
                {'error': 'Se requiere una evaluación aprobada para el contenido actual.', 'code': 'CURRENT_APPROVED_EVALUATION_REQUIRED'},
                status=status.HTTP_409_CONFLICT,
            )

        options = list(source.opciones.all())
        if source_model is PreguntaIA:
            source_options = [
                {'texto': option.texto, 'es_correcta': option.es_correcta}
                for option in options
            ]
        else:
            source_options = [
                {'texto': option.texto, 'es_correcta': option.es_correcta}
                for option in options
            ]
        try:
            validate_basic_question({
                'enunciado': source.enunciado,
                'dificultad': source.dificultad,
                'explicacion': source.explicacion,
                'competencia': getattr(source, 'competencia', None),
                'opciones': source_options,
            }, required_competence=source_model is Pregunta)
        except Exception as exc:
            return Response(
                {'error': 'La pregunta ya no supera la validación estructural.', 'detail': str(exc)},
                status=status.HTTP_409_CONFLICT,
            )

        target_data = {
            'area': source.area,
            'enunciado': source.enunciado,
            'tipo': getattr(source, 'tipo', 'seleccion_unica'),
            'dificultad': source.dificultad,
            'explicacion': source.explicacion,
            'active': True,
            'scope': 'general',
            'origin': 'ai' if source_model is PreguntaIA else (source.origin or 'other'),
            'created_by': getattr(source, 'created_by', None),
            'eligibility_status': 'eligible',
        }
        if hasattr(source, 'subarea_id'):
            target_data['subarea_id'] = source.subarea_id
            target_data['competencia'] = source.competencia
            target_data['imagen_url'] = source.imagen_url
        fingerprint = content_fingerprint({
            'area_id': source.area_id,
            'enunciado': source.enunciado,
            'opciones': source_options,
        })
        duplicate_query = Pregunta.objects.filter(
            scope='general',
            content_fingerprint=fingerprint,
        )
        if source_model is Pregunta and source.scope == 'general':
            duplicate_query = duplicate_query.exclude(pk=source.pk)
        if duplicate_query.exists():
            return Response({'error': 'La pregunta ya existe en el banco general.', 'code': 'DUPLICADO_EXACTO'}, status=status.HTTP_409_CONFLICT)

        try:
            with transaction.atomic():
                if source_type == 'imported':
                    official = source
                    official.active = True
                    official.eligibility_status = 'eligible'
                    official.save(update_fields=['active', 'eligibility_status'])
                    IncorporacionPreguntaIA.objects.create(
                        pregunta_origen=source,
                        pregunta=official,
                    )
                else:
                    official = Pregunta.objects.create(
                        **target_data,
                        content_fingerprint=fingerprint,
                    )
                    for order, option in enumerate(options):
                        OpcionRespuesta.objects.create(
                            pregunta=official,
                            texto=option.texto,
                            es_correcta=option.es_correcta,
                            orden=order,
                        )
                    official.content_fingerprint = content_fingerprint(official)
                    official.eligibility_status = 'eligible'
                    official.save(update_fields=['content_fingerprint', 'eligibility_status'])
                if source_model is PreguntaIA:
                    IncorporacionPreguntaIA.objects.create(
                        pregunta_ia=source,
                        pregunta=official,
                    )
                    source.promocionada = True
                    source.estado_validacion = 'aprobada'
                    source.save(update_fields=['promocionada', 'estado_validacion'])
                elif source_type == 'institutional':
                    IncorporacionPreguntaIA.objects.create(
                        pregunta_origen=source,
                        pregunta=official,
                    )
                RegistroAuditoriaPregunta.objects.create(
                    actor=actor,
                    accion=RegistroAuditoriaPregunta.ACCION_PROMOCION,
                    pregunta=official,
                    detalle={'origen': source_type, 'origen_id': source.pk},
                )
        except IntegrityError:
            return Response({'error': 'La pregunta ya fue incorporada o duplicada concurrentemente.', 'code': 'PROMOTION_CONFLICT'}, status=status.HTTP_409_CONFLICT)

    return Response({
        'message': 'Pregunta incorporada al banco general.',
        'pregunta_oficial_id': official.pk,
        'evaluation_digest': latest_evaluation.content_digest,
    }, status=status.HTTP_201_CREATED)


class PromocionarPreguntaInstitucionalView(APIView):
    permission_classes = [IsAuthenticated, IsSaberlyAdmin]

    def post(self, request, pk):
        return _promote_source(Pregunta, pk, source_type='institutional', actor=request.user)


class PromocionarPreguntaImportadaView(APIView):
    permission_classes = [IsAuthenticated, IsSaberlyAdmin]

    def post(self, request, pk):
        return _promote_source(Pregunta, pk, source_type='imported', actor=request.user)


class EvaluarPreguntaGeneralView(APIView):
    permission_classes = [IsAuthenticated, IsSaberlyAdmin]

    @transaction.atomic
    def post(self, request, source_type, pk):
        if source_type == 'ai':
            source = PreguntaIA.objects.select_for_update().filter(pk=pk).prefetch_related('opciones').first()
        elif source_type == 'institutional':
            source = Pregunta.objects.select_for_update().filter(pk=pk, scope='institutional').prefetch_related('opciones').first()
        elif source_type == 'imported':
            source = Pregunta.objects.select_for_update().filter(
                pk=pk,
                scope='general',
                active=False,
            ).prefetch_related('opciones').first()
        else:
            return Response({'error': 'Tipo de origen no válido.'}, status=status.HTTP_400_BAD_REQUEST)
        if source is None:
            return Response({'error': 'Pregunta no encontrada.'}, status=status.HTTP_404_NOT_FOUND)

        payload = request.data
        try:
            validate_basic_question(
                source,
                required_competence=source_type in {'institutional', 'imported'},
            )
            duplicate = find_question_duplicate(
                source,
                scope='general',
                exclude=('official', source.pk) if source_type in {'institutional', 'imported'} else None,
            )
            structural = 'approved'
            deterministic = payload.get('resultado_determinista', 'review')
            pedagogical = payload.get('resultado_pedagogico', 'review')
            curricular = payload.get('resultado_curricular', 'review')
            duplicates = {
                'DUPLICADO_EXACTO': 'rejected',
                'POSIBLE_DUPLICADO': 'review',
                'PREGUNTA_NUEVA': 'approved',
            }[duplicate['code']]
            dimensions = {
                'estructural': structural,
                'determinista': deterministic,
                'pedagogico': pedagogical,
                'curricular': curricular,
                'duplicados': duplicates,
            }
            decision = payload.get('decision', 'review')
            uncertainties = payload.get('incertidumbres', [])
            reasons = payload.get('razones', [])
            evaluation = create_review_evaluation(
                source,
                reviewer=request.user,
                decision=decision,
                dimensions=dimensions,
                reasons=reasons,
                uncertainties=uncertainties,
            )
        except ValidationError as exc:
            return Response({'error': 'Evaluación inválida.', 'detail': exc.message_dict if hasattr(exc, 'message_dict') else exc.messages}, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            'evaluation_id': evaluation.pk,
            'decision': evaluation.decision,
            'eligibility_status': source.eligibility_status,
            'content_digest': evaluation.content_digest,
            'duplicate_result': duplicate['code'],
        }, status=status.HTTP_201_CREATED)
