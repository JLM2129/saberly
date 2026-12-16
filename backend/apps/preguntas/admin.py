from django.contrib import admin
from .models import (
    Area,
    SubArea,
    Contexto,
    Pregunta,
    OpcionRespuesta,
    PreguntaIA,
    OpcionRespuestaIA,
    EvaluacionPreguntaIA,
    ProgresoDebilidad,
    SesionEntrenamiento,
    IntentoEntrenamiento,
)

class OpcionRespuestaInline(admin.TabularInline):
    model = OpcionRespuesta
    extra = 4
    fields = [
        'texto', 'es_correcta', 'orden', 'diagnostic_error_type',
        'diagnostic_mapping_validated', 'diagnostic_rationale',
    ]

class OpcionRespuestaIAInline(admin.TabularInline):
    model = OpcionRespuestaIA
    extra = 4
    fields = ['texto', 'es_correcta']

@admin.register(Area)
class AreaAdmin(admin.ModelAdmin):
    list_display = ['nombre', 'descripcion']
    search_fields = ['nombre']

@admin.register(SubArea)
class SubAreaAdmin(admin.ModelAdmin):
    list_display = ['nombre', 'area']
    list_filter = ['area']
    search_fields = ['nombre', 'area__nombre']

@admin.register(Contexto)
class ContextoAdmin(admin.ModelAdmin):
    list_display = ['titulo', 'area', 'tipo']
    list_filter = ['area', 'tipo']
    search_fields = ['titulo', 'contenido']
    fields = ['area', 'tipo', 'titulo', 'contenido', 'archivo', 'url_externa']

@admin.register(Pregunta)
class PreguntaAdmin(admin.ModelAdmin):
    list_display = ['id', 'enunciado_corto', 'scope', 'origin', 'institution', 'institutional_status', 'evaluation_status', 'eligibility_status', 'area', 'tipo', 'dificultad', 'competencia', 'active']
    list_filter = ['scope', 'origin', 'institution', 'institutional_status', 'eligibility_status', 'area', 'tipo', 'dificultad', 'competencia', 'active']
    search_fields = ['enunciado', 'explicacion']
    inlines = [OpcionRespuestaInline]
    readonly_fields = [
        'scope', 'origin', 'institution', 'created_by', 'institutional_status',
        'evaluation_status', 'eligibility_status', 'active',
    ]

    def has_add_permission(self, request):
        return False
    
    fieldsets = (
        ('Información Básica', {
            'fields': ('scope', 'origin', 'institution', 'created_by', 'institutional_status', 'eligibility_status', 'area', 'subarea', 'contexto', 'enunciado')
        }),
        ('Clasificación', {
            'fields': ('tipo', 'dificultad', 'competencia')
        }),
        ('Contenido Adicional', {
            'fields': ('imagen_url', 'explicacion', 'active'),
            'classes': ('collapse',)
        }),
    )
    
    def enunciado_corto(self, obj):
        return obj.enunciado[:75] + '...' if len(obj.enunciado) > 75 else obj.enunciado
    enunciado_corto.short_description = 'Enunciado'

    def save_formset(self, request, form, formset, change):
        instances = formset.save(commit=False)
        for deleted_object in formset.deleted_objects:
            deleted_object.delete()

        for instance in instances:
            if isinstance(instance, OpcionRespuesta) and instance.diagnostic_mapping_validated:
                previous = OpcionRespuesta.objects.filter(pk=instance.pk).values(
                    'diagnostic_mapping_validated',
                ).first()
                if not previous or not previous['diagnostic_mapping_validated']:
                    instance.validate_diagnostic_mapping(request.user)
            instance.save()

        formset.save_m2m()

@admin.register(OpcionRespuesta)
class OpcionRespuestaAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'pregunta_id', 'texto_corto', 'es_correcta', 'orden',
        'diagnostic_error_type', 'diagnostic_mapping_validated',
    ]
    list_filter = ['es_correcta', 'diagnostic_mapping_validated', 'diagnostic_error_type']
    fields = [
        'pregunta', 'texto', 'es_correcta', 'orden', 'diagnostic_error_type',
        'diagnostic_mapping_validated', 'diagnostic_rationale',
    ]
    search_fields = ['texto', 'pregunta__enunciado']

    def save_model(self, request, obj, form, change):
        previous = OpcionRespuesta.objects.filter(pk=obj.pk).values(
            'diagnostic_mapping_validated',
        ).first() if change else None
        if obj.diagnostic_mapping_validated and (
            not previous or not previous['diagnostic_mapping_validated']
        ):
            obj.validate_diagnostic_mapping(request.user)
        super().save_model(request, obj, form, change)

    def save_model(self, request, obj, form, change):
        previous = OpcionRespuesta.objects.filter(pk=obj.pk).values(
            'diagnostic_mapping_validated',
        ).first() if change else None
        if obj.diagnostic_mapping_validated and (
            not previous or not previous['diagnostic_mapping_validated']
        ):
            obj.validate_diagnostic_mapping(request.user)
        super().save_model(request, obj, form, change)
    
    def texto_corto(self, obj):
        return obj.texto[:50] + '...' if len(obj.texto) > 50 else obj.texto
    texto_corto.short_description = 'Texto'

@admin.register(PreguntaIA)
class PreguntaIAAdmin(admin.ModelAdmin):
    list_display = ['id', 'usuario', 'debilidad_objetivo', 'area', 'dificultad', 'estado_validacion', 'evaluation_status', 'eligibility_status', 'promocionada', 'created_at']
    list_filter = ['dificultad', 'estado_validacion', 'eligibility_status', 'promocionada', 'area']
    search_fields = ['enunciado', 'debilidad_objetivo', 'usuario__username']
    inlines = [OpcionRespuestaIAInline]


@admin.register(EvaluacionPreguntaIA)
class EvaluacionPreguntaIAAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'pregunta_ia', 'pregunta', 'decision', 'resultado_estructural',
        'resultado_determinista', 'resultado_pedagogico', 'resultado_curricular',
        'resultado_duplicados', 'evaluator_type', 'evaluada_at',
    ]
    list_filter = ['decision', 'evaluator_type', 'evaluada_at']
    readonly_fields = [field.name for field in EvaluacionPreguntaIA._meta.fields]
    search_fields = ['pregunta_ia__enunciado', 'pregunta__enunciado', 'content_digest']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

@admin.register(ProgresoDebilidad)
class ProgresoDebilidadAdmin(admin.ModelAdmin):
    list_display = ['usuario', 'debilidad', 'area', 'nivel_actual', 'intentos_totales', 'aciertos_totales', 'porcentaje_mejora', 'ultimo_entrenamiento']
    list_filter = ['nivel_actual', 'area']
    search_fields = ['debilidad', 'usuario__username']


@admin.register(SesionEntrenamiento)
class SesionEntrenamientoAdmin(admin.ModelAdmin):
    list_display = ['id', 'usuario', 'debilidad', 'nivel_actual', 'estado', 'preguntas_generadas', 'intentos_totales', 'creada_at']
    list_filter = ['estado', 'nivel_actual', 'area']
    search_fields = ['debilidad', 'usuario__username']


@admin.register(IntentoEntrenamiento)
class IntentoEntrenamientoAdmin(admin.ModelAdmin):
    list_display = ['id', 'sesion', 'pregunta_ia', 'numero_intento', 'es_correcta', 'pista_utilizada', 'ejemplo_utilizado', 'creado_at']
    list_filter = ['es_correcta', 'pista_utilizada', 'ejemplo_utilizado']
