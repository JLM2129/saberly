import os
import json
import zipfile
import shutil
import uuid
from pathlib import Path
from django.conf import settings

from rest_framework import viewsets, permissions, status
from rest_framework.decorators import api_view, permission_classes, action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import APIException, ValidationError
from django.db import IntegrityError, models, transaction

from .models import Area, Pregunta, SubArea, Contexto, OpcionRespuesta, RegistroAuditoriaPregunta
from .models import PreguntaIA
from .serializers import AreaSerializer, PreguntaSerializer, PreguntaBlindSerializer, PreguntaCreateSerializer
from .serializers import PreguntaIABlindSerializer
from apps.users.models import InstitutionMembership
from .services.question_lifecycle import (
    accessible_official_questions,
    content_fingerprint,
    find_question_duplicate,
    validate_basic_question,
)

from apps.preguntas.services.contexto_service import contar_preguntas_sin_contexto


class IsTeacher(permissions.BasePermission):
    """
    Permiso personalizado para verificar si el usuario es docente
    """
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        return bool(
            request.user.is_teacher
            or InstitutionMembership.objects.filter(
                user=request.user,
                role__in=['teacher', 'admin'],
            ).exists()
        )

class IsContentAdmin(permissions.BasePermission):
    """
    Permiso para usuarios que pueden importar contenido masivamente
    """
    def has_permission(self, request, view):
        return request.user and request.user.is_authenticated and request.user.is_content_admin


class IsSuperuserOrContentAdmin(permissions.BasePermission):
    """
    Funciones administrativas de contenido. is_staff no concede acceso por sí solo.
    """
    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and (user.is_superuser or user.is_content_admin))


class QuestionDuplicateConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = 'DUPLICADO_EXACTO'
    default_detail = 'La pregunta ya existe en este banco.'


class AreaViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Area.objects.all()
    serializer_class = AreaSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]

class PreguntaViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Standard CRUD for questions. 
    Admin can create/edit. Users usually just read via 'Simulacros' app, 
    but this endpoint is useful for listing questions or 'Practice Mode'.
    """
    queryset = Pregunta.objects.filter(active=True).select_related('contexto', 'subarea__area')

    serializer_class = PreguntaBlindSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]
    
    def get_queryset(self):
        queryset = accessible_official_questions(self.request.user).select_related(
            'contexto', 'subarea__area', 'institution'
        ).prefetch_related('opciones')
        area_id = self.request.query_params.get('area_id')
        if area_id:
            queryset = queryset.filter(area_id=area_id)
        return queryset

class PersonalQuestionBankView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        questions = PreguntaIA.objects.filter(usuario=request.user).prefetch_related('opciones')
        return Response(PreguntaIABlindSerializer(questions, many=True).data)

class TeacherPreguntaViewSet(viewsets.ModelViewSet):
    """
    ViewSet para que los docentes puedan crear, editar y eliminar preguntas
    """
    queryset = Pregunta.objects.filter(scope='institutional').select_related('contexto', 'area', 'subarea', 'institution').prefetch_related('opciones')
    permission_classes = [IsAuthenticated, IsTeacher]
    
    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return PreguntaCreateSerializer
        return PreguntaSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if user.is_superuser or user.is_content_admin:
            return queryset
        institution_ids = InstitutionMembership.objects.filter(
            user=user,
            role__in=['teacher', 'admin'],
        ).values_list('institution_id', flat=True)
        return queryset.filter(institution_id__in=institution_ids)

    def _teacher_institution(self, default_institution_id=None):
        memberships = InstitutionMembership.objects.filter(
            user=self.request.user,
            role__in=['teacher', 'admin'],
        ).select_related('institution')
        requested_institution = self.request.data.get('institution_id') or default_institution_id
        if requested_institution:
            membership = memberships.filter(institution_id=requested_institution).first()
        else:
            membership = memberships.first() if memberships.count() == 1 else None
        if memberships.count() > 1 and not requested_institution:
            raise ValidationError({'institution_id': 'Selecciona la institución en la que administrarás esta pregunta.'})
        if not membership:
            raise ValidationError({'institution': 'El docente no tiene una membresía institucional activa.'})
        return membership.institution

    def perform_create(self, serializer):
        institution = self._teacher_institution()
        data = dict(serializer.validated_data)
        data['opciones'] = serializer.validated_data['opciones']
        validate_basic_question(data, required_competence=True)
        duplicate = find_question_duplicate(
            data,
            scope='institutional',
            institution_id=institution.pk,
        )
        if duplicate['code'] == 'DUPLICADO_EXACTO':
            raise ValidationError({
                'duplicate': duplicate['code'],
                'similarity': duplicate['similarity'],
                'detail': 'La pregunta ya existe en el banco visible para esta institución.',
            })
        try:
            serializer.save(
                scope='institutional',
                origin='teacher',
                institution=institution,
                created_by=self.request.user,
                institutional_status='published',
                eligibility_status='review' if duplicate['code'] == 'POSIBLE_DUPLICADO' else 'pending',
                active=True,
            )
        except IntegrityError as exc:
            raise QuestionDuplicateConflict() from exc

    def perform_update(self, serializer):
        instance = self.get_object()
        institution = self._teacher_institution(default_institution_id=instance.institution_id)
        if instance.institution_id != institution.pk:
            raise ValidationError({'institution': 'No puedes modificar preguntas de otra institución.'})
        data = {
            'enunciado': serializer.validated_data.get('enunciado', instance.enunciado),
            'dificultad': serializer.validated_data.get('dificultad', instance.dificultad),
            'competencia': serializer.validated_data.get('competencia', instance.competencia),
            'explicacion': serializer.validated_data.get('explicacion', instance.explicacion),
            'opciones': serializer.validated_data.get('opciones', list(instance.opciones.all())),
        }
        validate_basic_question(data, required_competence=True)
        duplicate = find_question_duplicate(
            data,
            scope='institutional',
            institution_id=institution.pk,
            exclude=('official', instance.pk),
        )
        if duplicate['code'] == 'DUPLICADO_EXACTO':
            raise ValidationError({'duplicate': duplicate['code'], 'similarity': duplicate['similarity']})
        try:
            serializer.save(
                scope='institutional',
                origin='teacher',
                institution=institution,
                eligibility_status='review' if duplicate['code'] == 'POSIBLE_DUPLICADO' else 'pending',
                institutional_status='published',
                active=True,
            )
        except IntegrityError as exc:
            raise QuestionDuplicateConflict() from exc
    
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        
        # Retornar la pregunta creada con el serializer de lectura
        pregunta = serializer.instance
        response_serializer = PreguntaSerializer(pregunta, context=self.get_serializer_context())
        response_data = dict(response_serializer.data)
        if pregunta.eligibility_status == 'review':
            response_data['review_warning'] = 'Posible duplicado; requiere revisión antes de optar al banco general.'
            response_data['duplicate_status'] = 'POSIBLE_DUPLICADO'
        headers = self.get_success_headers(serializer.data)
        return Response(
            response_data,
            status=status.HTTP_201_CREATED, 
            headers=headers
        )
    
    @action(detail=True, methods=['post'], url_path='compartir')
    def compartir(self, request, pk=None):
        """
        Activa o desactiva la autorización para mostrar la pregunta fuera de la institución propietaria.
        Solo docentes/administradores con membresía en esa institución pueden decidirlo.
        """
        question = self.get_object()
        is_owner_member = InstitutionMembership.objects.filter(
            user=request.user,
            institution_id=question.institution_id,
            role__in=['teacher', 'admin'],
        ).exists()
        if not is_owner_member:
            return Response(
                {'detail': 'Solo la institución propietaria puede autorizar compartir esta pregunta.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        shared = request.data.get('shared_outside_institution')
        if not isinstance(shared, bool):
            raise ValidationError({'shared_outside_institution': 'Debe ser true o false.'})
        if shared and not (
            question.institutional_status == 'published'
            and question.eligibility_status == 'eligible'
            and question.active
        ):
            return Response(
                {'detail': 'Solo una pregunta publicada, activa y elegible puede compartirse.'},
                status=status.HTTP_409_CONFLICT,
            )
        anterior = question.shared_outside_institution
        if anterior == shared:
            serializer = PreguntaSerializer(question, context=self.get_serializer_context())
            return Response(serializer.data)
        with transaction.atomic():
            Pregunta.objects.filter(pk=question.pk).update(shared_outside_institution=shared)
            RegistroAuditoriaPregunta.objects.create(
                actor=request.user,
                accion=(
                    RegistroAuditoriaPregunta.ACCION_COMPARTIR
                    if shared
                    else RegistroAuditoriaPregunta.ACCION_RETIRAR_COMPARTIR
                ),
                pregunta=question,
                detalle={
                    'institucion_id': question.institution_id,
                    'anterior': anterior,
                    'nuevo': shared,
                },
            )
        question.shared_outside_institution = shared
        serializer = PreguntaSerializer(question, context=self.get_serializer_context())
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def my_questions(self, request):
        """
        Retorna todas las preguntas creadas (útil para estadísticas)
        """
        preguntas = self.get_queryset()
        page = self.paginate_queryset(preguntas)
        if page is not None:
            serializer = PreguntaSerializer(page, many=True, context=self.get_serializer_context())
            return self.get_paginated_response(serializer.data)
        
        serializer = PreguntaSerializer(preguntas, many=True, context=self.get_serializer_context())
        return Response(serializer.data)


@api_view(['POST'])
@permission_classes([IsSuperuserOrContentAdmin])
def assign_context_api(request):
    """
    Ya no asigna ni crea contextos automáticamente. Solo informa cuántas
    preguntas siguen sin contexto; la asignación es manual por contenido.
    """
    return Response({
        "status": "ok",
        "contextos_creados": 0,
        "preguntas_actualizadas": 0,
        "preguntas_sin_contexto": contar_preguntas_sin_contexto(),
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def upload_image_api(request):
    """
    Permite a docentes o admins subir una imagen al servidor (media/imagenes/).
    """
    if not (request.user.is_teacher or request.user.is_content_admin or request.user.is_superuser):
        return Response({"error": "No tienes permisos para subir imágenes."}, status=status.HTTP_403_FORBIDDEN)
    
    file_obj = request.FILES.get('image') or request.FILES.get('archivo') or request.FILES.get('file')
    if not file_obj:
        return Response({"error": "No se recibió ningún archivo de imagen."}, status=status.HTTP_400_BAD_REQUEST)
    
    ext = os.path.splitext(file_obj.name)[1].lower()
    valid_extensions = ['.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg']
    if ext not in valid_extensions:
        return Response({"error": f"Formato de archivo no permitido ({ext}). Formatos aceptados: {', '.join(valid_extensions)}"}, status=status.HTTP_400_BAD_REQUEST)
    
    safe_filename = f"{uuid.uuid4().hex[:12]}_{os.path.basename(file_obj.name)}"
    media_img_dir = Path(settings.MEDIA_ROOT) / "imagenes"
    media_img_dir.mkdir(parents=True, exist_ok=True)
    dest_path = media_img_dir / safe_filename
    
    with open(dest_path, 'wb+') as destination:
        for chunk in file_obj.chunks():
            destination.write(chunk)
            
    relative_path = f"imagenes/{safe_filename}"
    url = f"/media/{relative_path}"
    
    return Response({
        "status": "success",
        "url": url,
        "relative_path": relative_path,
        "filename": safe_filename
    })


def process_uploaded_file(uploaded_file, extract_images=False):
    """
    Soporta archivos .json y .zip. Si es .zip, extrae el JSON principal
    y opcionalmente extrae imágenes a MEDIA_ROOT/imagenes.
    """
    filename = uploaded_file.name.lower()
    imagenes_copiadas = 0

    if filename.endswith('.zip'):
        with zipfile.ZipFile(uploaded_file, 'r') as zip_ref:
            file_list = zip_ref.namelist()
            json_files = [f for f in file_list if f.endswith('.json') and not os.path.basename(f).startswith('.')]
            if not json_files:
                raise ValueError("El archivo ZIP no contiene ningún archivo .json válido.")
            
            main_json_name = json_files[0]
            json_content = zip_ref.read(main_json_name)
            data = json.loads(json_content.decode('utf-8'))

            if extract_images:
                media_img_dir = Path(settings.MEDIA_ROOT) / "imagenes"
                media_img_dir.mkdir(parents=True, exist_ok=True)

                for member in file_list:
                    if os.path.basename(member).startswith('.') or member.endswith('/'):
                        continue
                    ext = os.path.splitext(member)[1].lower()
                    if ext in ['.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp']:
                        target_filename = os.path.basename(member)
                        if target_filename:
                            dest_path = media_img_dir / target_filename
                            with zip_ref.open(member) as source_file, open(dest_path, 'wb') as target_file:
                                shutil.copyfileobj(source_file, target_file)
                            imagenes_copiadas += 1
        return data, imagenes_copiadas
    else:
        content = uploaded_file.read().decode('utf-8')
        data = json.loads(content)
        return data, 0


@api_view(['POST'])
@permission_classes([IsAuthenticated, IsContentAdmin])
def validate_import_api(request):
    """
    Valida un archivo JSON o ZIP con preguntas y retorna errores, duplicados y preview.
    """
    if 'file' not in request.FILES:
        return Response({"error": "No se envió ningún archivo."}, status=400)

    try:
        data, _ = process_uploaded_file(request.FILES['file'], extract_images=False)
    except Exception as e:
        return Response({"error": f"Formato de archivo inválido: {str(e)}"}, status=400)
    
    area_nombre = data.get('nombre')
    if not area_nombre:
        return Response({"error": "El archivo debe especificar el 'nombre' del área."}, status=400)
    
    try:
        area = Area.objects.get(nombre__iexact=area_nombre)
    except Area.DoesNotExist:
        return Response({"error": f"El área '{area_nombre}' no existe en el sistema."}, status=400)
    
    preguntas_existentes = set(Pregunta.objects.filter(area=area).values_list('enunciado', flat=True))
    
    preview = []
    errores = []
    stats = {'total': 0, 'nuevas': 0, 'duplicadas': 0, 'con_error': 0}
    
    contextos = data.get('contextos', [])
    for ctx_idx, ctx_data in enumerate(contextos):
        ctx_text = ctx_data.get('contexto', '')
        preguntas = ctx_data.get('preguntas', [])
        
        for preg_idx, preg_data in enumerate(preguntas):
            stats['total'] += 1
            enunciado = preg_data.get('enunciado')
            if not enunciado:
                errores.append(f"Pregunta {stats['total']}: Falta el enunciado.")
                stats['con_error'] += 1
                continue
            
            es_duplicada = enunciado in preguntas_existentes
            
            opciones = preg_data.get('opciones', [])
            correctas = sum(1 for o in opciones if o.get('es_correcta'))
            
            error_pregunta = None
            if len(opciones) < 2:
                error_pregunta = "Debe tener al menos 2 opciones."
            elif correctas != 1:
                error_pregunta = f"Debe tener exactamente 1 respuesta correcta (tiene {correctas})."
                
            if error_pregunta:
                errores.append(f"Pregunta '{enunciado[:30]}...': {error_pregunta}")
                stats['con_error'] += 1
                estado = 'error'
            elif es_duplicada:
                stats['duplicadas'] += 1
                estado = 'duplicada'
            else:
                stats['nuevas'] += 1
                estado = 'ok'
                
            preview.append({
                'id_tmp': stats['total'],
                'enunciado': enunciado,
                'contexto': ctx_text[:50] + '...' if ctx_text else None,
                'dificultad': preg_data.get('dificultad', 'media'),
                'estado': estado,
                'opciones_count': len(opciones)
            })
            
    return Response({
        "stats": stats,
        "errores": errores,
        "preview": preview,
        "area_id": area.id
    })


def normalize_archivo_path(archivo_raw):
    if not archivo_raw or not isinstance(archivo_raw, str):
        return None

    archivo = archivo_raw.strip()
    if not archivo:
        return None

    if archivo.startswith('http://') or archivo.startswith('https://') or archivo.startswith('data:'):
        return archivo

    if archivo.startswith('/'):
        archivo = archivo.lstrip('/')
    if archivo.startswith('media/'):
        archivo = archivo[len('media/'):]
    if not archivo.startswith('imagenes/'):
        archivo = f'imagenes/{archivo}'

    return archivo


def normalize_contexto_type(tipo_raw):
    aliases = {
        'grafico': 'grafica',
        'lectura_graficos': 'grafica',
    }
    return aliases.get(tipo_raw, tipo_raw)


@api_view(['POST'])
@permission_classes([IsAuthenticated, IsContentAdmin])
def confirm_import_api(request):
    """
    Importa efectivamente las preguntas e imágenes del archivo JSON o ZIP.
    """
    if 'file' not in request.FILES:
        return Response({"error": "No se envió ningún archivo."}, status=400)

    try:
        data, imagenes_copiadas = process_uploaded_file(request.FILES['file'], extract_images=True)
        ignorar_duplicadas = request.POST.get('ignorar_duplicadas', 'true') == 'true'
    except Exception as e:
        return Response({"error": f"Formato de archivo inválido: {str(e)}"}, status=400)
    
    area = Area.objects.get(nombre__iexact=data.get('nombre'))
    importadas = 0
    ignoradas = 0
    revision_manual = 0
    
    contextos = data.get('contextos', [])
    for ctx_data in contextos:
        preguntas_validas_en_ctx = []
        for preg_data in ctx_data.get('preguntas', []):
            try:
                validate_basic_question(preg_data, required_competence=True)
            except ValidationError:
                ignoradas += 1
                continue

            duplicate = find_question_duplicate(preg_data, scope='general')
            if duplicate['code'] == 'DUPLICADO_EXACTO':
                ignoradas += 1
                continue
            if duplicate['code'] == 'POSIBLE_DUPLICADO':
                revision_manual += 1
                ignoradas += 1
                continue
                
            preguntas_validas_en_ctx.append(preg_data)
            
        if not preguntas_validas_en_ctx:
            continue
            
        # Crear contexto
        contexto = None
        archivo_raw = ctx_data.get('archivo') or ctx_data.get('imagen')
        url_ext = ctx_data.get('url_externa')
        if ctx_data.get('contexto') or archivo_raw or url_ext:
            archivo_normalizado = normalize_archivo_path(archivo_raw)
            contexto = Contexto.objects.create(
                area=area,
                tipo=normalize_contexto_type(ctx_data.get('tipo', 'texto')),
                contenido=ctx_data.get('contexto', ''),
                archivo=archivo_normalizado,
                url_externa=url_ext
            )
        
        for preg_data in preguntas_validas_en_ctx:
            imagen_url_raw = preg_data.get('imagen_url') or preg_data.get('imagen')
            imagen_url_norm = normalize_archivo_path(imagen_url_raw) if imagen_url_raw else None

            nueva_pregunta = Pregunta.objects.create(
                area=area,
                origin='official_import',
                active=False,
                eligibility_status='pending',
                contexto=contexto,
                enunciado=preg_data.get('enunciado'),
                tipo=preg_data.get('tipo', 'seleccion_unica'),
                dificultad=preg_data.get('dificultad', 'media'),
                competencia=preg_data.get('competencia', 'interpretar'),
                explicacion=preg_data.get('explicacion', ''),
                imagen_url=imagen_url_norm
            )
            
            for opc_idx, opc_data in enumerate(preg_data.get('opciones', [])):
                OpcionRespuesta.objects.create(
                    pregunta=nueva_pregunta,
                    texto=opc_data.get('texto'),
                    es_correcta=opc_data.get('es_correcta', False),
                    orden=opc_idx + 1
                )
            nueva_pregunta.content_fingerprint = content_fingerprint(nueva_pregunta)
            nueva_pregunta.save(update_fields=['content_fingerprint'])
            importadas += 1
            
    return Response({
        "status": "success",
        "importadas": importadas,
        "ignoradas": ignoradas,
        "revision_manual": revision_manual,
        "imagenes_extraidas": imagenes_copiadas
    })


from django.db.models import Count
@api_view(['GET'])
@permission_classes([IsAuthenticated, IsContentAdmin])
def db_stats_api(request):
    """
    Retorna la cantidad de preguntas en la base de datos agrupadas por área.
    """
    areas = Area.objects.annotate(total_preguntas=Count('preguntas')).values('id', 'nombre', 'total_preguntas')
    total = sum(a['total_preguntas'] for a in areas)
    
    return Response({
        "total": total,
        "areas": list(areas)
    })


