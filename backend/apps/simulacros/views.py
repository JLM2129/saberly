import logging
import random
from uuid import UUID
from django.db import transaction
from django.db.models import Q
from rest_framework import viewsets, views, status, permissions
from rest_framework.response import Response
from django.utils import timezone
from .models import Simulacro, DetalleSimulacro
from apps.preguntas.models import Pregunta, OpcionRespuesta, ProgresoDebilidad
from apps.preguntas.services.question_lifecycle import accessible_official_questions
from .serializers import SimulacroSerializer

logger = logging.getLogger(__name__)

class SimulacroViewSet(viewsets.ReadOnlyModelViewSet):
    """
    List user's history of Simulacros.
    """
    serializer_class = SimulacroSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        qs = (
            Simulacro.objects
            .filter(usuario=self.request.user)
            .prefetch_related(
                'detalles__pregunta__area',
                'detalles__pregunta__contexto',
                'detalles__pregunta__opciones'
            )
            .order_by('-fecha_inicio')
        )
        return qs


def registrar_progreso_simulacro(detalle, usuario):
    if not detalle.opcion_seleccionada:
        return

    pregunta = detalle.pregunta
    debilidad = pregunta.subarea.nombre if pregunta.subarea else pregunta.area.nombre
    progreso = ProgresoDebilidad.objects.filter(
        usuario=usuario,
        debilidad=debilidad,
    ).first()

    if not progreso and not detalle.es_correcta:
        progreso = ProgresoDebilidad.objects.create(
            usuario=usuario,
            debilidad=debilidad,
            area=pregunta.area,
        )

    if progreso:
        progreso.registrar_intento(
            es_correcta=detalle.es_correcta,
            dificultad=pregunta.dificultad,
            origen='simulacro',
        )

class GenerarSimulacroView(views.APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        """
        Payload: { "tipo": "full" | "80%" | "60%" | "40%" | "20%" }
        """
        tipo = request.data.get('tipo', '20%')
        
        # Mapeo de porcentajes al total de 278 preguntas
        TOTAL_BASE = 278
        mapping = {
            '100%': TOTAL_BASE,
            '80%': int(TOTAL_BASE * 0.8),
            '60%': int(TOTAL_BASE * 0.6),
            '40%': int(TOTAL_BASE * 0.4),
            '20%': int(TOTAL_BASE * 0.2),
        }
        
        # Compatibilidad con el tipo anterior "general"
        if tipo == 'general' or tipo not in mapping:
            total_preguntas = mapping.get('20%')
        else:
            total_preguntas = mapping[tipo]

        from apps.preguntas.models import Area
        areas = Area.objects.all()
        num_areas = areas.count()
        
        if num_areas == 0:
            return Response({"error": "No hay áreas definidas en la base de datos."}, status=status.HTTP_400_BAD_REQUEST)

        # Preguntas por área (distribución equitativa)
        preguntas_por_area = total_preguntas // num_areas
        restante = total_preguntas % num_areas

        preguntas_finales = []
        available_questions = accessible_official_questions(request.user)
        
        for i, area in enumerate(areas):
            cantidad_a_tomar = preguntas_por_area + (restante if i == 0 else 0)
            
            qs_con_img = list(available_questions.filter(area=area).filter(
                Q(contexto__archivo__isnull=False) & ~Q(contexto__archivo='') |
                Q(imagen_url__isnull=False) & ~Q(imagen_url='')
            ).order_by('?'))

            ids_con_img = set(p.id for p in qs_con_img)
            qs_sin_img = list(available_questions.filter(area=area).exclude(id__in=ids_con_img).order_by('?'))

            cuota_img = min(len(qs_con_img), max(1, int(cantidad_a_tomar * 0.35)))
            tomadas_img = qs_con_img[:cuota_img]
            cuota_sin = cantidad_a_tomar - len(tomadas_img)
            tomadas_sin = qs_sin_img[:cuota_sin]

            seleccion_area = tomadas_img + tomadas_sin
            random.shuffle(seleccion_area)
            preguntas_finales.extend(seleccion_area)

        if not preguntas_finales:
            return Response({"error": "No hay preguntas disponibles para generar el simulacro."}, status=status.HTTP_400_BAD_REQUEST)
        
        simulacro = Simulacro.objects.create(usuario=request.user)
        
        detalles = []
        for p in preguntas_finales:
            detalles.append(DetalleSimulacro(simulacro=simulacro, pregunta=p))
        
        DetalleSimulacro.objects.bulk_create(detalles)

        serializer = SimulacroSerializer(simulacro)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

class FinalizarSimulacroView(views.APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        try:
            simulacro = (
                Simulacro.objects
                .filter(pk=pk, usuario=request.user)
                .prefetch_related(
                    'detalles__pregunta__contexto',
                    'detalles__pregunta__opciones',
                )
                .first()
            )
        except Exception:
            simulacro = None

        if not simulacro:
            return Response({"error": "Simulacro no encontrado"}, status=status.HTTP_404_NOT_FOUND)

        if simulacro.completado:
            return Response({"error": "Este simulacro ya fue completado"}, status=status.HTTP_400_BAD_REQUEST)

        respuestas = request.data.get('respuestas', [])
        tiempo = request.data.get('tiempo_segundos', 0)

        for resp in respuestas:
            p_id = resp.get('pregunta_id')
            op_id = resp.get('opcion_id')

            try:
                detalle = DetalleSimulacro.objects.get(simulacro=simulacro, pregunta_id=p_id)
                opcion = OpcionRespuesta.objects.get(id=op_id, pregunta_id=detalle.pregunta_id)

                detalle.opcion_seleccionada = opcion
                detalle.es_correcta = opcion.es_correcta
                detalle.save()
            except (DetalleSimulacro.DoesNotExist, OpcionRespuesta.DoesNotExist):
                continue

        for detalle in simulacro.detalles.select_related('pregunta__subarea', 'pregunta__area').all():
            registrar_progreso_simulacro(detalle, request.user)
            try:
                from apps.student_model.services import StudentModelService
                StudentModelService.record_simulacro_detail(detalle)
            except Exception:
                logger.exception('No se pudo registrar la observación del detalle de simulacro %s', detalle.pk)

        simulacro.tiempo_usado_segundos = tiempo
        simulacro.puntaje_total = simulacro.calcular_puntaje()
        simulacro.fecha_fin = timezone.now()
        simulacro.completado = True
        simulacro.save()

        return Response({"mensaje": "Simulacro finalizado correctamente"}, status=status.HTTP_200_OK)

class SincronizarOfflineView(views.APIView):
    permission_classes = [permissions.IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        """
        Recibe un simulacro completado en modo offline y lo persiste en la BD.
        Intenta reconstruir DetalleSimulacro haciendo match por texto de enunciado.
        Payload esperado: { puntaje, correctas, total, tiempo_usado_segundos, detalles: [...] }
        """
        data = request.data
        client_id = data.get('client_simulation_id')
        if not client_id:
            return Response(
                {'error': 'Debe proporcionar client_simulation_id para sincronizar el simulacro.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            client_id = UUID(str(client_id))
        except (TypeError, ValueError, AttributeError):
            return Response({'error': 'client_simulation_id no es un UUID válido.'}, status=status.HTTP_400_BAD_REQUEST)

        puntaje = data.get('puntaje', 0)
        tiempo = data.get('tiempo_usado_segundos', 0)
        detalles = data.get('detalles', [])

        simulacro, created = Simulacro.objects.get_or_create(
            usuario=request.user,
            client_simulation_id=client_id,
            defaults={
                'completado': True,
                'puntaje_total': puntaje,
                'tiempo_usado_segundos': tiempo,
                'fecha_fin': timezone.now(),
            },
        )

        if not created:
            self._record_observations(simulacro)
            return Response({
                'status': 'sincronizado',
                'id': simulacro.id,
                'detalles_guardados': simulacro.detalles.count(),
                'detalles_recibidos': len(detalles),
            }, status=status.HTTP_200_OK)

        # Intentar reconstruir DetalleSimulacro buscando la pregunta por enunciado
        detalles_a_crear = []
        preguntas_incluidas = set()
        for det in detalles:
            pregunta_data = det.get('pregunta', {})
            enunciado     = pregunta_data.get('enunciado', '').strip()

            if not enunciado:
                continue

            # Buscar pregunta oficial por texto de enunciado (exacto o similar)
            pregunta_obj = accessible_official_questions(request.user).filter(
                enunciado=enunciado,
            ).first()

            if pregunta_obj and pregunta_obj.pk not in preguntas_incluidas:
                preguntas_incluidas.add(pregunta_obj.pk)
                # Intentar hallar la opción seleccionada
                opcion_seleccionada = None
                opcion_seleccionada_texto = None

                # El objeto offline puede tener opcion_seleccionada como ID local o texto
                opciones_offline = pregunta_data.get('opciones', [])
                opcion_id_local  = det.get('opcion_seleccionada')

                for op in opciones_offline:
                    if op.get('id') == opcion_id_local:
                        opcion_seleccionada_texto = op.get('texto', '').strip()
                        break

                if opcion_seleccionada_texto:
                    opcion_seleccionada = OpcionRespuesta.objects.filter(
                        pregunta=pregunta_obj,
                        texto=opcion_seleccionada_texto
                    ).first()

                es_correcta = bool(opcion_seleccionada and opcion_seleccionada.es_correcta)

                detalles_a_crear.append(DetalleSimulacro(
                    simulacro=simulacro,
                    pregunta=pregunta_obj,
                    opcion_seleccionada=opcion_seleccionada,
                    es_correcta=es_correcta
                ))

        if detalles_a_crear:
            DetalleSimulacro.objects.bulk_create(detalles_a_crear)

            self._record_observations(simulacro)

            # Recalcular puntaje real basado en los detalles reconstruidos
            correctas_reales = sum(1 for d in detalles_a_crear if d.es_correcta)
            if detalles_a_crear:
                simulacro.puntaje_total = (correctas_reales / len(detalles_a_crear)) * 100
                simulacro.save()

        return Response({
            "status": "sincronizado",
            "id": simulacro.id,
            "detalles_guardados": len(detalles_a_crear),
            "detalles_recibidos": len(detalles)
        }, status=status.HTTP_201_CREATED)

    @staticmethod
    def _record_observations(simulacro):
        from apps.student_model.services import StudentModelService

        for detalle in simulacro.detalles.select_related(
            'simulacro__usuario', 'pregunta__area', 'pregunta__subarea'
        ):
            try:
                StudentModelService.record_simulacro_detail(detalle)
            except Exception:
                logger.exception(
                    'No se pudo guardar observación/hipótesis del detalle offline %s',
                    detalle.pk,
                )


class SincronizarPartidasOfflineView(views.APIView):
    """
    Recibe una lista de partidas de juegos guardadas en modo offline
    y las persiste en la BD.
    Payload: [ { tipo_juego, puntaje_total, preguntas_correctas, preguntas_incorrectas, max_combo }, ... ]
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from apps.juegos.models import PartidaDesafio

        partidas_data = request.data if isinstance(request.data, list) else [request.data]
        creadas = 0

        for p in partidas_data:
            try:
                PartidaDesafio.objects.create(
                    usuario=request.user,
                    tipo_juego=p.get('tipo_juego', 'quick'),
                    puntaje_total=p.get('puntaje_total', 0),
                    preguntas_correctas=p.get('preguntas_correctas', 0),
                    preguntas_incorrectas=p.get('preguntas_incorrectas', 0),
                    max_combo=p.get('max_combo', 0),
                )
                creadas += 1
            except Exception as e:
                continue

        return Response({
            "status": "sincronizado",
            "partidas_guardadas": creadas
        }, status=status.HTTP_201_CREATED)
