from django.db import models, transaction
from django.db.models.expressions import BaseExpression
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
import hashlib
import random
import re

ERROR_DIAGNOSIS_CHOICES = [
    ('conceptual', 'Conceptual'),
    ('interpretation', 'Interpretación'),
    ('procedure_calculation', 'Procedimiento o cálculo'),
    ('concept_confusion', 'Confusión entre conceptos'),
    ('attention', 'Atención'),
    ('unknown', 'No determinado'),
]

EVALUATION_DECISION_CHOICES = [
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
    ('review', 'Requires review'),
]
EVALUATION_DIMENSION_RESULT_CHOICES = [
    ('pending', 'Pending or not evaluated'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
    ('review', 'Uncertain or requires review'),
    ('not_applicable', 'Not applicable'),
]
EVALUATOR_TYPE_CHOICES = [
    ('deterministic', 'Determinista'),
    ('ai', 'IA'),
    ('human', 'Humana'),
]


class OpcionRespuestaQuerySet(models.QuerySet):
    DIAGNOSTIC_FIELDS = {
        'pregunta', 'pregunta_id', 'es_correcta',
        'diagnostic_error_type', 'diagnostic_rationale', 'diagnostic_mapping_validated',
    }
    VALIDATION_METADATA_FIELDS = {
        'diagnostic_validated_by', 'diagnostic_validated_by_id',
        'diagnostic_validated_at', 'diagnostic_validation_digest',
    }
    CONTENT_FIELDS = {'pregunta', 'pregunta_id', 'texto', 'es_correcta', 'orden'}

    def _invalidate_questions(self, question_ids):
        if question_ids:
            Pregunta.objects.filter(pk__in=set(question_ids)).update(
                eligibility_status='pending',
                content_fingerprint='',
            )

    def update(self, **kwargs):
        if self.VALIDATION_METADATA_FIELDS.intersection(kwargs) and kwargs.get(
            'diagnostic_mapping_validated'
        ) is not False:
            raise ValidationError('La identidad y huella solo se asignan mediante validación autenticada.')
        if (
            'diagnostic_mapping_validated' in kwargs
            and kwargs['diagnostic_mapping_validated'] is not False
        ):
            raise ValidationError('Usa validate_diagnostic_mapping() con un validador autenticado.')
        if kwargs.get('diagnostic_mapping_validated') is False:
            kwargs.setdefault('diagnostic_validated_by', None)
            kwargs.setdefault('diagnostic_validated_at', None)
            kwargs.setdefault('diagnostic_validation_digest', '')
        content_changed = bool(self.CONTENT_FIELDS.intersection(kwargs))
        question_ids = list(self.values_list('pregunta_id', flat=True)) if content_changed else []
        if content_changed and 'pregunta_id' in kwargs and not isinstance(kwargs['pregunta_id'], BaseExpression):
            question_ids.append(kwargs['pregunta_id'])
        changed_fields = self.DIAGNOSTIC_FIELDS.intersection(kwargs)
        if changed_fields:
            with transaction.atomic(using=self.db):
                validated = self.filter(diagnostic_mapping_validated=True)
                for field in changed_fields:
                    value = kwargs[field]
                    if isinstance(value, BaseExpression):
                        continue
                    validated = validated.exclude(**{field: value})
                models.QuerySet.update(
                    validated,
                    diagnostic_mapping_validated=False,
                    diagnostic_validated_by=None,
                    diagnostic_validated_at=None,
                    diagnostic_validation_digest='',
                )
                updated = super().update(**kwargs)
                if content_changed:
                    self._invalidate_questions(question_ids)
                return updated
        updated = super().update(**kwargs)
        if content_changed:
            self._invalidate_questions(question_ids)
        return updated

    def bulk_create(self, objs, **kwargs):
        objs = list(objs)
        if any(obj.diagnostic_mapping_validated for obj in objs):
            raise ValidationError('Los mapeos validados requieren validación autenticada individual.')
        inserted = super().bulk_create(objs, **kwargs)
        self._invalidate_questions(obj.pregunta_id for obj in objs)
        return inserted

    def bulk_update(self, objs, fields, **kwargs):
        if self.VALIDATION_METADATA_FIELDS.intersection(fields):
            raise ValidationError('La metadata de validación no se puede alterar mediante bulk_update().')
        objs = list(objs)
        if 'diagnostic_mapping_validated' in fields and any(
            obj.diagnostic_mapping_validated for obj in objs
        ):
            raise ValidationError('La validación autenticada no se puede cambiar mediante bulk_update().')
        content_changed = bool(self.CONTENT_FIELDS.intersection(fields))
        old_question_ids = []
        if content_changed:
            old_question_ids = list(self.filter(pk__in=[obj.pk for obj in objs]).values_list('pregunta_id', flat=True))
        updated = super().bulk_update(objs, fields, **kwargs)
        if content_changed:
            self._invalidate_questions([*old_question_ids, *(obj.pregunta_id for obj in objs)])
        return updated

    def delete(self):
        question_ids = list(self.values_list('pregunta_id', flat=True))
        result = super().delete()
        self._invalidate_questions(question_ids)
        return result

class Area(models.Model):
    nombre = models.CharField(max_length=100, unique=True)
    descripcion = models.TextField(blank=True)

    def __str__(self):
        return self.nombre

    class Meta:
        verbose_name = 'Área'
        verbose_name_plural = 'Áreas'


class SubArea(models.Model):
    """Mantiene compatibilidad con estructura anterior"""
    area = models.ForeignKey(Area, related_name='subareas', on_delete=models.CASCADE)
    nombre = models.CharField(max_length=100)

    def __str__(self):
        return f"{self.area.nombre} - {self.nombre}"

    class Meta:
        verbose_name = 'Sub-área'
        verbose_name_plural = 'Sub-áreas'


class ContextoQuerySet(models.QuerySet):
    CONTENT_FIELDS = {'area', 'area_id', 'tipo', 'titulo', 'contenido', 'archivo', 'url_externa'}

    def _invalidate_questions(self, context_ids):
        question_ids = Pregunta.objects.filter(contexto_id__in=set(context_ids)).values_list('pk', flat=True)
        Pregunta.objects.filter(pk__in=question_ids).update(
            eligibility_status='pending',
            content_fingerprint='',
        )

    def update(self, **kwargs):
        content_changed = bool(self.CONTENT_FIELDS.intersection(kwargs))
        context_ids = list(self.values_list('pk', flat=True)) if content_changed else []
        updated = super().update(**kwargs)
        if content_changed:
            self._invalidate_questions(context_ids)
        return updated

    def bulk_update(self, objs, fields, batch_size=None):
        objs = list(objs)
        content_changed = bool(self.CONTENT_FIELDS.intersection(fields))
        updated = super().bulk_update(objs, fields, batch_size=batch_size)
        if content_changed:
            self._invalidate_questions(obj.pk for obj in objs)
        return updated

    def delete(self):
        context_ids = list(self.values_list('pk', flat=True))
        self._invalidate_questions(context_ids)
        return super().delete()


class Contexto(models.Model):
    """
    Contexto compartido para preguntas del ICFES.
    Puede ser un texto, imagen, tabla o gráfica que sirve para varias preguntas.
    """
    TIPO_CONTEXTO = [
        ('texto', 'Texto'),
        ('imagen', 'Imagen'),
        ('tabla', 'Tabla'),
        ('grafica', 'Gráfica'),
        ('audio', 'Audio'),
    ]

    area = models.ForeignKey(Area, on_delete=models.CASCADE, related_name='contextos')
    tipo = models.CharField(max_length=50, choices=TIPO_CONTEXTO)
    titulo = models.CharField(max_length=200, blank=True, help_text="Título del contexto")
    contenido = models.TextField(
        help_text="Texto del contexto o descripción si es imagen/gráfica/tabla"
    )
    archivo = models.ImageField(
        upload_to='contextos/',
        null=True,
        blank=True,
        help_text="Opcional: imagen, tabla o gráfica"
    )
    url_externa = models.URLField(
        blank=True,
        null=True,
        help_text="URL alternativa para recursos externos"
    )
    objects = ContextoQuerySet.as_manager()

    def __str__(self):
        return f"{self.area.nombre} - {self.tipo} - {self.titulo or 'Sin título'}"

    def save(self, *args, **kwargs):
        content_fields = {'area_id', 'tipo', 'titulo', 'contenido', 'archivo', 'url_externa'}
        changed = not self.pk
        if self.pk and not self._state.adding:
            previous = type(self).objects.filter(pk=self.pk).values(*content_fields).first()
            changed = bool(previous and any(previous[field] != getattr(self, field) for field in content_fields))
        super().save(*args, **kwargs)
        if changed:
            Pregunta.objects.filter(contexto_id=self.pk).update(
                eligibility_status='pending',
                content_fingerprint='',
            )

    def delete(self, *args, **kwargs):
        Pregunta.objects.filter(contexto_id=self.pk).update(
            eligibility_status='pending',
            content_fingerprint='',
        )
        return super().delete(*args, **kwargs)

    class Meta:
        verbose_name = 'Contexto'
        verbose_name_plural = 'Contextos'


class PreguntaQuerySet(models.QuerySet):
    CONTENT_FIELDS = {
        'scope', 'origin', 'institution', 'institution_id', 'area', 'area_id',
        'subarea', 'subarea_id', 'contexto', 'contexto_id', 'enunciado', 'tipo',
        'dificultad', 'competencia', 'explicacion', 'imagen_url',
    }

    def _invalidate_eligibility(self, question_ids):
        models.QuerySet.update(
            self.model.objects.filter(pk__in=set(question_ids)),
            eligibility_status='pending',
            content_fingerprint='',
        )

    def update(self, **kwargs):
        question_ids = list(self.values_list('pk', flat=True))
        content_changed = bool(self.CONTENT_FIELDS.intersection(kwargs))
        updated = super().update(**kwargs)
        if content_changed:
            self._invalidate_eligibility(question_ids)
            if kwargs.get('active') is True:
                models.QuerySet.update(
                    self.model.objects.filter(pk__in=question_ids, scope='general'),
                    active=False,
                )
        return updated

    def bulk_update(self, objs, fields, batch_size=None):
        objs = list(objs)
        content_changed = bool(self.CONTENT_FIELDS.intersection(fields))
        updated = super().bulk_update(objs, fields, batch_size=batch_size)
        if content_changed:
            self._invalidate_eligibility(obj.pk for obj in objs)
            models.QuerySet.update(
                self.model.objects.filter(pk__in=[obj.pk for obj in objs], scope='general'),
                active=False,
            )
        return updated


class Pregunta(models.Model):
    """
    Pregunta del ICFES con soporte para múltiples tipos y contextos.
    """
    TIPO_PREGUNTA = [
        ('seleccion_unica', 'Selección múltiple única'),
        ('asociada_contexto', 'Asociada a contexto'),
        ('interpretacion', 'Interpretación de datos'),
        ('analisis', 'Análisis de situación'),
        ('inferencia', 'Inferencia'),
        ('error_conceptual', 'Identificación de error'),
        ('lectura_critica', 'Lectura crítica'),
        ('razonamiento_cuantitativo', 'Razonamiento cuantitativo'),
        ('ingles_parte1', 'Inglés - Parte 1 (Léxico)'),
        ('ingles_parte2', 'Inglés - Parte 2 (Avisos)'),
        ('ingles_parte3', 'Inglés - Parte 3 (Conversación)'),
        ('ingles_parte4', 'Inglés - Parte 4 (Gramática)'),
        ('ingles_parte5', 'Inglés - Parte 5 (Comprensión)'),
        ('ingles_parte6', 'Inglés - Parte 6 (Inferencial)'),
        ('ingles_parte7', 'Inglés - Parte 7 (Léxico/Gramática)'),
    ]
    
    DIFICULTAD_CHOICES = [
        ('facil', 'Fácil'),
        ('media', 'Media'),
        ('dificil', 'Difícil'),
    ]

    COMPETENCIA_CHOICES = [
        ('interpretar', 'Interpretar'),
        ('argumentar', 'Argumentar'),
        ('proponer', 'Proponer'),
        ('modelar', 'Modelar'),
        ('razonar', 'Razonar'),
        ('comunicar', 'Comunicar'),
        ('inferir', 'Inferir'),
        ('analizar', 'Analizar'),
    ]

    SCOPE_CHOICES = [
        ('general', 'Banco general'),
        ('institutional', 'Banco institucional'),
    ]
    ORIGIN_CHOICES = [
        ('official_import', 'Importación oficial'),
        ('teacher', 'Docente'),
        ('ai', 'Inteligencia artificial'),
        ('other', 'Otra fuente autorizada'),
    ]
    INSTITUTIONAL_STATUS_CHOICES = [
        ('pending', 'Pendiente'),
        ('basic_validated', 'Validada básicamente'),
        ('published', 'Publicada en la institución'),
        ('rejected', 'Rechazada'),
    ]

    scope = models.CharField(max_length=16, choices=SCOPE_CHOICES, default='general')
    origin = models.CharField(max_length=24, choices=ORIGIN_CHOICES, null=True, blank=True)
    institution = models.ForeignKey(
        'users.Institution',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='questions',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='authored_questions',
    )
    institutional_status = models.CharField(
        max_length=20,
        choices=INSTITUTIONAL_STATUS_CHOICES,
        null=True,
        blank=True,
    )
    eligibility_status = models.CharField(
        max_length=16,
        choices=[
            ('pending', 'Pendiente'),
            ('eligible', 'Elegible'),
            ('rejected', 'Rechazada'),
            ('review', 'Revisión requerida'),
        ],
        null=True,
        blank=True,
    )
    content_fingerprint = models.CharField(max_length=64, blank=True, default='')

    # Relaciones
    area = models.ForeignKey(Area, on_delete=models.CASCADE, related_name='preguntas')
    subarea = models.ForeignKey(
        SubArea,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='preguntas',
        help_text="Opcional: para compatibilidad con estructura anterior"
    )
    contexto = models.ForeignKey(
        Contexto,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='preguntas',
        help_text="Contexto compartido (texto, imagen, tabla, etc.)"
    )

    # Campos principales
    enunciado = models.TextField(help_text="Texto de la pregunta")
    tipo = models.CharField(max_length=30, choices=TIPO_PREGUNTA, default='seleccion_unica')
    dificultad = models.CharField(max_length=20, choices=DIFICULTAD_CHOICES, default='media')
    competencia = models.CharField(
        max_length=100,
        choices=COMPETENCIA_CHOICES,
        default='interpretar',
        help_text="Competencia que evalúa la pregunta"
    )
    
    # Campos adicionales
    explicacion = models.TextField(
        blank=True,
        help_text="Explicación de la respuesta correcta"
    )
    imagen_url = models.URLField(
        blank=True,
        null=True,
        help_text="URL de imagen específica de la pregunta (si aplica)"
    )
    active = models.BooleanField(default=True)
    shared_outside_institution = models.BooleanField(
        default=False,
        help_text="Autorización explícita de la institución propietaria para mostrarla fuera de ella. Requiere elegibilidad.",
    )
    objects = PreguntaQuerySet.as_manager()
    
    # Metadatos
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        if self.subarea:
            return f"{self.subarea.nombre} - {self.enunciado[:50]}"
        return f"{self.area.nombre} - {self.enunciado[:50]}"

    def save(self, *args, **kwargs):
        content_fields = {
            'scope', 'origin', 'institution_id', 'area_id', 'subarea_id',
            'enunciado', 'tipo', 'dificultad', 'competencia', 'explicacion',
            'imagen_url', 'contexto_id',
        }
        if self.pk and not self._state.adding:
            previous = type(self).objects.filter(pk=self.pk).values(*content_fields).first()
            if previous and any(previous[field] != getattr(self, field) for field in content_fields):
                self.eligibility_status = 'pending'
                self.content_fingerprint = ''
                self.shared_outside_institution = False
                if self.scope == 'general' and self.active:
                    self.active = False
                if kwargs.get('update_fields') is not None:
                    kwargs['update_fields'] = set(kwargs['update_fields']) | {
                        'eligibility_status', 'content_fingerprint', 'shared_outside_institution',
                    }
                    if self.scope == 'general':
                        kwargs['update_fields'].add('active')
        super().save(*args, **kwargs)

    @property
    def evaluation_status(self):
        evaluation = self.evaluaciones.order_by('-evaluada_at', '-id').first()
        if not evaluation:
            return 'not_evaluated'
        from apps.preguntas.services.question_lifecycle import evaluation_content_digest
        if evaluation.content_digest != evaluation_content_digest(self):
            return 'stale'
        return evaluation.decision

    def obtener_opciones_aleatorias(self):
        """
        Retorna las opciones en orden aleatorio con letras asignadas.
        """
        opciones = list(self.opciones.all())
        random.shuffle(opciones)
        
        letras = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H']
        return {
            letras[i]: opciones[i]
            for i in range(min(len(opciones), len(letras)))
        }

    class Meta:
        verbose_name = 'Pregunta'
        verbose_name_plural = 'Preguntas'
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(scope='general', institution__isnull=True)
                    | models.Q(scope='institutional', institution__isnull=False)
                ),
                name='question_scope_institution_consistent',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(scope='general')
                    | models.Q(scope='institutional', origin='teacher', origin__isnull=False)
                ),
                name='institutional_question_teacher_origin',
            ),
            models.UniqueConstraint(
                fields=['content_fingerprint'],
                condition=models.Q(scope='general') & ~models.Q(content_fingerprint=''),
                name='unique_general_question_fingerprint',
            ),
            models.UniqueConstraint(
                fields=['institution', 'content_fingerprint'],
                condition=models.Q(scope='institutional') & ~models.Q(content_fingerprint=''),
                name='unique_institution_question_fingerprint',
            ),
        ]


class OpcionRespuesta(models.Model):
    """
    Opción de respuesta para una pregunta.
    Soporta múltiples opciones (A-H para inglés Parte 1, por ejemplo).
    """
    pregunta = models.ForeignKey(
        Pregunta,
        related_name='opciones',
        on_delete=models.CASCADE
    )
    texto = models.TextField()
    es_correcta = models.BooleanField(default=False)
    orden = models.IntegerField(
        default=0,
        help_text="Orden de presentación (0 para aleatorio)"
    )
    diagnostic_error_type = models.CharField(
        max_length=32,
        choices=ERROR_DIAGNOSIS_CHOICES,
        blank=True,
        default='',
    )
    diagnostic_mapping_validated = models.BooleanField(default=False)
    diagnostic_rationale = models.TextField(blank=True)
    diagnostic_validated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='validated_distractor_mappings',
    )
    diagnostic_validated_at = models.DateTimeField(null=True, blank=True)
    diagnostic_validation_digest = models.CharField(max_length=64, blank=True, default='')

    objects = OpcionRespuestaQuerySet.as_manager()

    def save(self, *args, **kwargs):
        changed = True
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                'pregunta_id', 'texto', 'es_correcta', 'orden',
            ).first()
            changed = bool(previous and any(
                previous[field] != getattr(self, field)
                for field in ('pregunta_id', 'texto', 'es_correcta', 'orden')
            ))
        super().save(*args, **kwargs)
        if changed:
            Pregunta.objects.filter(pk=self.pregunta_id).update(
                eligibility_status='pending',
                content_fingerprint='',
            )

    def delete(self, *args, **kwargs):
        question_id = self.pregunta_id
        result = super().delete(*args, **kwargs)
        Pregunta.objects.filter(pk=question_id).update(
            eligibility_status='pending',
            content_fingerprint='',
        )
        return result

    @classmethod
    def diagnostic_error_types(cls):
        return {value for value, _ in ERROR_DIAGNOSIS_CHOICES}

    def validate_diagnostic_mapping(self, validator):
        if not validator or not validator.is_authenticated:
            raise ValidationError('La validación requiere un usuario autenticado.')
        if not validator.is_superuser:
            raise ValidationError('Solo un administrador autorizado puede validar mapeos de distractores.')
        if self.es_correcta:
            raise ValidationError('Solo se pueden mapear distractores incorrectos.')
        if self.diagnostic_error_type not in self.diagnostic_error_types():
            raise ValidationError({'diagnostic_error_type': 'Selecciona una categoría permitida.'})
        if not self.diagnostic_rationale or not self.diagnostic_rationale.strip():
            raise ValidationError({'diagnostic_rationale': 'La justificación no puede quedar vacía.'})

        self.diagnostic_rationale = self.diagnostic_rationale.strip()
        self.diagnostic_mapping_validated = True
        self.diagnostic_validated_by = validator
        self.diagnostic_validated_at = timezone.now()
        self.diagnostic_validation_digest = self.current_diagnostic_digest()
        self._diagnostic_validation_authorized = True

    def current_diagnostic_digest(self):
        mapping = f'{self.pregunta_id}|{int(self.es_correcta)}|{self.diagnostic_error_type}|{self.diagnostic_rationale.strip()}'
        return hashlib.sha256(mapping.encode('utf-8')).hexdigest()

    def save(self, *args, **kwargs):
        allowed_types = self.diagnostic_error_types()
        if self.diagnostic_error_type not in allowed_types | {''}:
            raise ValidationError({'diagnostic_error_type': 'La categoría no pertenece a la taxonomía permitida.'})

        previous = None
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                'pregunta_id', 'es_correcta', 'diagnostic_error_type', 'diagnostic_rationale',
                'diagnostic_mapping_validated', 'diagnostic_validated_by_id',
                'diagnostic_validated_at', 'diagnostic_validation_digest',
            ).first()
            if previous and previous['diagnostic_mapping_validated'] and (
                previous['pregunta_id'] != self.pregunta_id
                or previous['es_correcta'] != self.es_correcta
                or previous['diagnostic_error_type'] != self.diagnostic_error_type
                or previous['diagnostic_rationale'] != self.diagnostic_rationale
            ):
                self.diagnostic_mapping_validated = False
                self.diagnostic_validated_by = None
                self.diagnostic_validated_at = None
                self.diagnostic_validation_digest = ''
                if kwargs.get('update_fields') is not None:
                    kwargs['update_fields'] = set(kwargs['update_fields']) | {
                        'diagnostic_mapping_validated',
                        'diagnostic_validated_by',
                        'diagnostic_validated_at',
                        'diagnostic_validation_digest',
                    }

        if self.diagnostic_mapping_validated:
            was_validated = bool(previous and previous['diagnostic_mapping_validated'])
            if not was_validated and not getattr(self, '_diagnostic_validation_authorized', False):
                raise ValidationError('La validación debe realizarse mediante validate_diagnostic_mapping().')
            if was_validated and previous and (
                previous['diagnostic_validated_by_id'] != self.diagnostic_validated_by_id
                or previous['diagnostic_validated_at'] != self.diagnostic_validated_at
                or previous['diagnostic_validation_digest'] != self.diagnostic_validation_digest
            ) and not getattr(self, '_diagnostic_validation_authorized', False):
                raise ValidationError('Los metadatos de validación solo cambian mediante validación autenticada.')
            if self.es_correcta:
                raise ValidationError('Solo se pueden validar distractores incorrectos.')
            if self.diagnostic_error_type not in allowed_types:
                raise ValidationError({'diagnostic_error_type': 'Una validación requiere una categoría permitida.'})
            if not self.diagnostic_rationale or not self.diagnostic_rationale.strip():
                raise ValidationError({'diagnostic_rationale': 'Una validación requiere una justificación.'})
            if not self.diagnostic_validated_by_id or not self.diagnostic_validated_at:
                raise ValidationError('Una validación requiere validador autenticado y fecha.')
            self.diagnostic_rationale = self.diagnostic_rationale.strip()
            if self.diagnostic_validation_digest != self.current_diagnostic_digest():
                raise ValidationError('El mapeo cambió después de su validación; debe validarse nuevamente.')

        if not self.diagnostic_mapping_validated:
            self.diagnostic_validated_by = None
            self.diagnostic_validated_at = None
            self.diagnostic_validation_digest = ''

        was_invalidated = bool(previous and previous['diagnostic_mapping_validated'] and not self.diagnostic_mapping_validated)
        if was_invalidated and kwargs.get('update_fields') is not None:
            kwargs['update_fields'] = set(kwargs['update_fields']) | {
                'diagnostic_mapping_validated',
                'diagnostic_validated_by',
                'diagnostic_validated_at',
                'diagnostic_validation_digest',
            }
        super().save(*args, **kwargs)
        if hasattr(self, '_diagnostic_validation_authorized'):
            del self._diagnostic_validation_authorized

    @property
    def has_validated_diagnostic_mapping(self):
        return bool(
            not self.es_correcta
            and self.diagnostic_mapping_validated
            and self.diagnostic_error_type
            and self.diagnostic_rationale.strip()
            and self.diagnostic_error_type in self.diagnostic_error_types()
            and self.diagnostic_validated_by_id
            and self.diagnostic_validated_at
            and self.diagnostic_validation_digest == self.current_diagnostic_digest()
        )

    def __str__(self):
        return f"{self.texto[:50]} - {'✓' if self.es_correcta else '✗'}"

    class Meta:
        verbose_name = 'Opción de respuesta'
        verbose_name_plural = 'Opciones de respuesta'
        ordering = ['orden', 'id']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(diagnostic_error_type__in=[''] + [
                    value for value, _ in ERROR_DIAGNOSIS_CHOICES
                ]),
                name='diagnostic_mapping_category_in_taxonomy',
            ),
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(diagnostic_mapping_validated=False)
                        & models.Q(diagnostic_validated_at__isnull=True)
                        & models.Q(diagnostic_validated_by__isnull=True)
                        & models.Q(diagnostic_validation_digest='')
                    )
                    | (
                        models.Q(diagnostic_mapping_validated=True)
                        & models.Q(es_correcta=False)
                        & ~models.Q(diagnostic_error_type='')
                        & ~models.Q(diagnostic_rationale='')
                        & models.Q(diagnostic_validated_by__isnull=False)
                        & models.Q(diagnostic_validated_at__isnull=False)
                        & ~models.Q(diagnostic_validation_digest='')
                    )
                ),
                name='validated_distractor_mapping_has_evidence',
            ),
        ]


class Flashcard(models.Model):
    """
    Cartas de estudio generadas por IA basadas en errores del usuario.
    """
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='flashcards'
    )
    pregunta_relacionada = models.ForeignKey(
        Pregunta,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='flashcards_generadas'
    )
    frente = models.TextField()
    dorso = models.TextField()
    debilidad = models.CharField(max_length=150, blank=True, default='')
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Flashcard - {self.user.username} - {self.fecha_creacion.date()}"

    class Meta:
        verbose_name = 'Flashcard'
        verbose_name_plural = 'Flashcards'
        ordering = ['-fecha_creacion']


class SesionEntrenamiento(models.Model):
    ESTADO_CHOICES = [
        ('activa', 'Activa'),
        ('completada', 'Completada'),
        ('cancelada', 'Cancelada'),
    ]

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='sesiones_entrenamiento'
    )
    debilidad = models.CharField(max_length=150)
    area = models.ForeignKey(Area, on_delete=models.CASCADE, related_name='sesiones_entrenamiento')
    nivel_inicial = models.CharField(max_length=20, choices=Pregunta.DIFICULTAD_CHOICES, default='facil')
    nivel_actual = models.CharField(max_length=20, choices=Pregunta.DIFICULTAD_CHOICES, default='facil')
    preguntas_generadas = models.IntegerField(default=0)
    intentos_totales = models.IntegerField(default=0)
    aciertos_totales = models.IntegerField(default=0)
    estado = models.CharField(max_length=20, choices=ESTADO_CHOICES, default='activa')
    creada_at = models.DateTimeField(auto_now_add=True)
    finalizada_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-creada_at']


class PreguntaIAQuerySet(models.QuerySet):
    CONTENT_FIELDS = {
        'area', 'area_id', 'debilidad_objetivo', 'enunciado', 'dificultad',
        'pista', 'ejemplo', 'explicacion',
    }

    def _invalidate_eligibility(self, question_ids):
        models.QuerySet.update(
            self.model.objects.filter(pk__in=set(question_ids)),
            eligibility_status='pending',
            content_fingerprint='',
        )

    def update(self, **kwargs):
        content_changed = bool(self.CONTENT_FIELDS.intersection(kwargs))
        question_ids = list(self.values_list('pk', flat=True)) if content_changed else []
        updated = super().update(**kwargs)
        if content_changed:
            self._invalidate_eligibility(question_ids)
        return updated

    def bulk_update(self, objs, fields, batch_size=None):
        objs = list(objs)
        content_changed = bool(self.CONTENT_FIELDS.intersection(fields))
        updated = super().bulk_update(objs, fields, batch_size=batch_size)
        if content_changed:
            self._invalidate_eligibility(obj.pk for obj in objs)
        return updated


class PreguntaIA(models.Model):
    """
    Pregunta dinámica generada por IA para refuerzo personalizado.
    """
    ESTADO_VALIDACION_CHOICES = [
        ('pendiente', 'Pendiente'),
        ('aprobada', 'Aprobada'),
        ('rechazada', 'Rechazada'),
    ]

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='preguntas_ia'
    )
    sesion = models.ForeignKey(
        SesionEntrenamiento,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='preguntas'
    )
    debilidad_objetivo = models.CharField(
        max_length=150,
        help_text="Concepto o tema de debilidad específica, e.g. proporcionalidad"
    )
    area = models.ForeignKey(
        Area,
        on_delete=models.CASCADE,
        related_name='preguntas_ia'
    )
    enunciado = models.TextField(help_text="Texto de la pregunta generada")
    dificultad = models.CharField(
        max_length=20,
        choices=Pregunta.DIFICULTAD_CHOICES,
        default='media'
    )
    pista = models.TextField(blank=True, help_text="Scaffolding Nivel 1: pista socrática")
    ejemplo = models.TextField(blank=True, help_text="Scaffolding Nivel 2: ejemplo resuelto")
    explicacion = models.TextField(blank=True, help_text="Scaffolding Nivel 3: explicación completa")
    
    # Metadatos e indicadores pedagógicos
    tasa_exito = models.FloatField(default=0.0, help_text="Tasa de éxito del estudiante en esta pregunta")
    veces_respondida = models.IntegerField(default=0)
    veces_correcta = models.IntegerField(default=0)
    
    estado_validacion = models.CharField(
        max_length=20,
        choices=ESTADO_VALIDACION_CHOICES,
        default='pendiente'
    )
    promocionada = models.BooleanField(default=False)
    eligibility_status = models.CharField(
        max_length=16,
        choices=[
            ('pending', 'Pendiente'),
            ('eligible', 'Elegible'),
            ('rejected', 'Rechazada'),
            ('review', 'Revisión requerida'),
        ],
        null=True,
        blank=True,
    )
    content_fingerprint = models.CharField(max_length=64, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    objects = PreguntaIAQuerySet.as_manager()

    def __str__(self):
        return f"PreguntaIA - {self.usuario.username} - {self.debilidad_objetivo} - {self.enunciado[:50]}"

    def save(self, *args, **kwargs):
        content_fields = {
            'area_id', 'debilidad_objetivo', 'enunciado', 'dificultad',
            'pista', 'ejemplo', 'explicacion',
        }
        if self.pk and not self._state.adding:
            previous = type(self).objects.filter(pk=self.pk).values(*content_fields).first()
            if previous and any(previous[field] != getattr(self, field) for field in content_fields):
                self.eligibility_status = 'pending'
                self.content_fingerprint = ''
                if kwargs.get('update_fields') is not None:
                    kwargs['update_fields'] = set(kwargs['update_fields']) | {
                        'eligibility_status', 'content_fingerprint',
                    }
        super().save(*args, **kwargs)

    @property
    def evaluation_status(self):
        evaluation = self.evaluaciones.order_by('-evaluada_at', '-id').first()
        if not evaluation:
            return 'not_evaluated'
        from apps.preguntas.services.question_lifecycle import evaluation_content_digest
        if evaluation.content_digest != evaluation_content_digest(self):
            return 'stale'
        return evaluation.decision

    class Meta:
        verbose_name = 'Pregunta IA'
        verbose_name_plural = 'Preguntas IA'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['usuario', 'content_fingerprint'],
                condition=~models.Q(content_fingerprint=''),
                name='unique_personal_ai_question_fingerprint',
            ),
        ]


class OpcionRespuestaIAQuerySet(models.QuerySet):
    def _invalidate_questions(self, question_ids):
        PreguntaIA.objects.filter(pk__in=set(question_ids)).update(
            eligibility_status='pending',
            content_fingerprint='',
        )

    def update(self, **kwargs):
        question_ids = list(self.values_list('pregunta_ia_id', flat=True))
        if 'pregunta_ia_id' in kwargs:
            question_ids.append(kwargs['pregunta_ia_id'])
        updated = super().update(**kwargs)
        self._invalidate_questions(question_ids)
        return updated

    def bulk_create(self, objs, **kwargs):
        objs = list(objs)
        inserted = super().bulk_create(objs, **kwargs)
        self._invalidate_questions(obj.pregunta_ia_id for obj in objs)
        return inserted

    def bulk_update(self, objs, fields, batch_size=None):
        objs = list(objs)
        question_ids = list(self.filter(pk__in=[obj.pk for obj in objs]).values_list(
            'pregunta_ia_id', flat=True,
        ))
        question_ids.extend(obj.pregunta_ia_id for obj in objs)
        updated = super().bulk_update(objs, fields, batch_size=batch_size)
        self._invalidate_questions(question_ids)
        return updated

    def delete(self):
        question_ids = list(self.values_list('pregunta_ia_id', flat=True))
        result = super().delete()
        self._invalidate_questions(question_ids)
        return result


class OpcionRespuestaIA(models.Model):
    """
    Opción de respuesta para una pregunta IA.
    """
    pregunta_ia = models.ForeignKey(
        PreguntaIA,
        related_name='opciones',
        on_delete=models.CASCADE
    )
    texto = models.TextField()
    es_correcta = models.BooleanField(default=False)
    objects = OpcionRespuestaIAQuerySet.as_manager()

    def save(self, *args, **kwargs):
        changed = True
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                'pregunta_ia_id', 'texto', 'es_correcta',
            ).first()
            changed = bool(previous and any(
                previous[field] != getattr(self, field)
                for field in ('pregunta_ia_id', 'texto', 'es_correcta')
            ))
        super().save(*args, **kwargs)
        if changed:
            PreguntaIA.objects.filter(pk=self.pregunta_ia_id).update(
                eligibility_status='pending',
                content_fingerprint='',
            )

    def delete(self, *args, **kwargs):
        question_id = self.pregunta_ia_id
        result = super().delete(*args, **kwargs)
        PreguntaIA.objects.filter(pk=question_id).update(
            eligibility_status='pending',
            content_fingerprint='',
        )
        return result

    def __str__(self):
        return f"{self.texto[:50]} - {'✓' if self.es_correcta else '✗'}"

    class Meta:
        verbose_name = 'Opción de respuesta IA'
        verbose_name_plural = 'Opciones de respuesta IA'


class IncorporacionPreguntaIA(models.Model):
    pregunta_ia = models.OneToOneField(
        PreguntaIA,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='incorporacion',
    )
    pregunta_origen = models.OneToOneField(
        Pregunta,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='promocion_general',
    )
    pregunta = models.OneToOneField(
        Pregunta,
        on_delete=models.PROTECT,
        related_name='incorporacion_ia',
    )
    creada_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Incorporación de pregunta IA'
        verbose_name_plural = 'Incorporaciones de preguntas IA'
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(pregunta_ia__isnull=False, pregunta_origen__isnull=True)
                    | models.Q(pregunta_ia__isnull=True, pregunta_origen__isnull=False)
                ),
                name='incorporation_exactly_one_source',
            ),
        ]


class RegistroAuditoriaQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Los registros de auditoría no se pueden modificar.')

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError('Los registros de auditoría no se pueden modificar.')

    def delete(self):
        raise ValidationError('Los registros de auditoría no se pueden eliminar.')

    def bulk_create(self, objs, *args, **kwargs):
        # Los registros se crean con save() para que pasen por las validaciones del modelo.
        raise ValidationError('Los registros de auditoría solo se pueden crear con save().')


class RegistroAuditoriaPregunta(models.Model):
    ACCION_COMPARTIR = 'compartir'
    ACCION_RETIRAR_COMPARTIR = 'retirar_compartir'
    ACCION_PROMOCION = 'promocion'
    ACCIONES = [
        (ACCION_COMPARTIR, 'Compartir fuera de la institución'),
        (ACCION_RETIRAR_COMPARTIR, 'Retirar compartir'),
        (ACCION_PROMOCION, 'Promoción al banco oficial'),
    ]

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='registros_auditoria_preguntas',
    )
    accion = models.CharField(max_length=32, choices=ACCIONES)
    pregunta = models.ForeignKey(
        Pregunta,
        on_delete=models.PROTECT,
        related_name='registros_auditoria',
    )
    detalle = models.JSONField(default=dict, blank=True)
    creada_at = models.DateTimeField(auto_now_add=True)

    objects = RegistroAuditoriaQuerySet.as_manager()

    class Meta:
        ordering = ['-creada_at', '-id']
        verbose_name = 'Registro de auditoría de pregunta'
        verbose_name_plural = 'Registros de auditoría de preguntas'

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError('Los registros de auditoría no se pueden modificar.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Los registros de auditoría no se pueden eliminar.')


class EvaluacionPreguntaIAQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Las evaluaciones históricas no se pueden modificar.')

    def bulk_create(
        self,
        objs,
        batch_size=None,
        ignore_conflicts=False,
        update_conflicts=False,
        update_fields=None,
        unique_fields=None,
    ):
        if update_conflicts:
            raise ValidationError('bulk_create(update_conflicts=True) está prohibido para evaluaciones históricas.')
        objs = list(objs)
        for obj in objs:
            obj.provenance_contract_version = obj.PROVENANCE_CONTRACT_VERSION
            obj.full_clean()
        return super().bulk_create(
            objs,
            batch_size=batch_size,
            ignore_conflicts=ignore_conflicts,
            update_conflicts=update_conflicts,
            update_fields=update_fields,
            unique_fields=unique_fields,
        )

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError('Las evaluaciones históricas no se pueden modificar.')

    def delete(self):
        raise ValidationError('Las evaluaciones históricas no se pueden eliminar.')


class EvaluacionPreguntaIA(models.Model):
    PROVENANCE_CONTRACT_VERSION = 1

    pregunta_ia = models.ForeignKey(
        PreguntaIA,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='evaluaciones',
    )
    pregunta = models.ForeignKey(
        Pregunta,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='evaluaciones',
    )
    evaluada_at = models.DateTimeField(auto_now_add=True)
    decision = models.CharField(max_length=10, choices=EVALUATION_DECISION_CHOICES)
    resultado_estructural = models.CharField(
        max_length=15,
        choices=EVALUATION_DIMENSION_RESULT_CHOICES,
        default='pending',
    )
    resultado_determinista = models.CharField(
        max_length=15,
        choices=EVALUATION_DIMENSION_RESULT_CHOICES,
        default='pending',
    )
    resultado_pedagogico = models.CharField(
        max_length=15,
        choices=EVALUATION_DIMENSION_RESULT_CHOICES,
        default='pending',
    )
    resultado_curricular = models.CharField(
        max_length=15,
        choices=EVALUATION_DIMENSION_RESULT_CHOICES,
        default='pending',
    )
    resultado_duplicados = models.CharField(
        max_length=15,
        choices=EVALUATION_DIMENSION_RESULT_CHOICES,
        default='pending',
    )
    resultados_detallados = models.JSONField(default=dict, blank=True)
    razones_aprobacion = models.JSONField(default=list, blank=True)
    razones_rechazo = models.JSONField(default=list, blank=True)
    advertencias = models.JSONField(default=list, blank=True)
    incertidumbres = models.JSONField(default=list, blank=True)
    observaciones = models.JSONField(default=list, blank=True)
    calidad_policy_version = models.CharField(max_length=64, blank=True, default='')
    curricular_policy_version = models.CharField(max_length=64, blank=True, default='')
    duplicados_policy_version = models.CharField(max_length=64, blank=True, default='')
    elegibilidad_policy_version = models.CharField(max_length=64, blank=True, default='')
    evaluator_type = models.CharField(
        max_length=20,
        choices=EVALUATOR_TYPE_CHOICES,
        default='ai',
        help_text='Tipo de evaluador que emitió la decisión: determinista, IA o revisión humana.',
    )
    evaluator_version = models.CharField(max_length=64)
    evaluator_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='evaluaciones_pregunta_ia',
    )
    evaluator_provider = models.CharField(max_length=64, blank=True, default='')
    evaluator_model = models.CharField(max_length=128, blank=True, default='')
    evaluator_component = models.CharField(max_length=128, blank=True, default='')
    provenance_contract_version = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        editable=False,
    )
    content_digest = models.CharField(
        max_length=64,
        blank=True,
        default='',
        help_text=(
            'SHA-256 hexadecimal del JSON canónico UTF-8 con claves ordenadas '
            'y formato compacto de enunciado y opciones IA ordenadas por ID; '
            'se conservan exactamente los textos almacenados.'
        ),
    )

    objects = EvaluacionPreguntaIAQuerySet.as_manager()

    class Meta:
        verbose_name = 'Evaluación de pregunta IA'
        verbose_name_plural = 'Evaluaciones de preguntas IA'
        ordering = ['-evaluada_at', '-id']
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(pregunta_ia__isnull=False, pregunta__isnull=True)
                    | models.Q(pregunta_ia__isnull=True, pregunta__isnull=False)
                ),
                name='eval_pregunta_ia_exactly_one_source',
            ),
            models.CheckConstraint(
                condition=models.Q(decision__in=[
                    value for value, _ in EVALUATION_DECISION_CHOICES
                ]),
                name='eval_pregunta_ia_decision_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(resultado_estructural__in=[
                    value for value, _ in EVALUATION_DIMENSION_RESULT_CHOICES
                ]),
                name='eval_pregunta_ia_estructural_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(resultado_determinista__in=[
                    value for value, _ in EVALUATION_DIMENSION_RESULT_CHOICES
                ]),
                name='eval_pregunta_ia_determinista_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(resultado_pedagogico__in=[
                    value for value, _ in EVALUATION_DIMENSION_RESULT_CHOICES
                ]),
                name='eval_pregunta_ia_pedagogico_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(resultado_curricular__in=[
                    value for value, _ in EVALUATION_DIMENSION_RESULT_CHOICES
                ]),
                name='eval_pregunta_ia_curricular_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(resultado_duplicados__in=[
                    value for value, _ in EVALUATION_DIMENSION_RESULT_CHOICES
                ]),
                name='eval_pregunta_ia_duplicados_valid',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(content_digest='')
                    | models.Q(content_digest__regex=r'^[0-9A-Fa-f]{64}$')
                ),
                name='eval_pregunta_ia_content_digest_format',
            ),
            models.CheckConstraint(
                condition=(
                    ~models.Q(decision='approved')
                    | (
                        models.Q(resultado_estructural='approved')
                        & models.Q(resultado_determinista='approved')
                        & models.Q(resultado_pedagogico='approved')
                        & (
                            models.Q(resultado_curricular='approved')
                            | models.Q(resultado_curricular='not_applicable')
                        )
                        & models.Q(resultado_duplicados='approved')
                    )
                ),
                name='eval_pregunta_ia_approved_decision_coherent',
            ),
            models.CheckConstraint(
                condition=(
                    ~models.Q(decision='rejected')
                    | (
                        models.Q(resultado_estructural='rejected')
                        | models.Q(resultado_determinista='rejected')
                        | models.Q(resultado_pedagogico='rejected')
                        | models.Q(resultado_curricular='rejected')
                        | models.Q(resultado_duplicados='rejected')
                    )
                ),
                name='eval_pregunta_ia_rejected_decision_coherent',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(provenance_contract_version__isnull=True)
                    | (
                        models.Q(provenance_contract_version=1)
                        & (
                            (
                                models.Q(evaluator_type='human')
                                & models.Q(evaluator_user__isnull=False)
                            )
                            | (
                                models.Q(evaluator_type='ai')
                                & models.Q(evaluator_provider__regex=r'\S')
                                & models.Q(evaluator_model__regex=r'\S')
                            )
                            | (
                                models.Q(evaluator_type='deterministic')
                                & models.Q(evaluator_component__regex=r'\S')
                            )
                        )
                    )
                ),
                name='eval_pregunta_ia_provenance_contract_valid',
            ),
        ]

    def clean(self):
        super().clean()
        if self.content_digest and not re.fullmatch(r'[0-9A-Fa-f]{64}', self.content_digest):
            raise ValidationError({'content_digest': 'El digest debe ser un SHA-256 hexadecimal válido de 64 caracteres.'})

        self.evaluator_provider = self.evaluator_provider.strip()
        self.evaluator_model = self.evaluator_model.strip()
        self.evaluator_component = self.evaluator_component.strip()

        if self.provenance_contract_version == self.PROVENANCE_CONTRACT_VERSION:
            if self.evaluator_type == 'human' and not self.evaluator_user_id:
                raise ValidationError({'evaluator_user': 'La evaluación humana requiere un usuario evaluador.'})
            if self.evaluator_type == 'ai':
                if not self.evaluator_provider:
                    raise ValidationError({'evaluator_provider': 'La evaluación IA requiere un proveedor no vacío.'})
                if not self.evaluator_model:
                    raise ValidationError({'evaluator_model': 'La evaluación IA requiere un modelo no vacío.'})
            if self.evaluator_type == 'deterministic' and not self.evaluator_component:
                raise ValidationError({'evaluator_component': 'La evaluación determinista requiere un componente no vacío.'})
        elif self.provenance_contract_version is not None:
            raise ValidationError({'provenance_contract_version': 'La versión del contrato de procedencia no es compatible.'})

        if self.decision == 'approved':
            conditions = {
                'resultado_estructural': 'approved',
                'resultado_determinista': 'approved',
                'resultado_pedagogico': 'approved',
                'resultado_curricular': 'approved',
                'resultado_duplicados': 'approved',
            }
            if self.resultado_curricular == 'not_applicable':
                del conditions['resultado_curricular']
            mismatches = [field for field, expected in conditions.items() if getattr(self, field) != expected]
            if mismatches:
                raise ValidationError({'decision': 'Una decisión approved exige que todas las dimensiones obligatorias estén aprobadas o, en el caso curricular, no aplicables.'})

            required_policy_versions = [
                'calidad_policy_version',
                'curricular_policy_version',
                'duplicados_policy_version',
                'elegibilidad_policy_version',
            ]
            for field_name in required_policy_versions:
                value = str(getattr(self, field_name) or '').strip()
                if not value:
                    raise ValidationError({field_name: 'Una decisión approved debe incluir la versión de la política aplicada.'})

        if self.decision == 'rejected':
            rejected_dimensions = [
                self.resultado_estructural,
                self.resultado_determinista,
                self.resultado_pedagogico,
                self.resultado_curricular,
                self.resultado_duplicados,
            ]
            if 'rejected' not in rejected_dimensions:
                raise ValidationError({'decision': 'Una evaluación rechazada debe incluir al menos una dimensión rechazada.'})

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Las evaluaciones históricas no se pueden modificar.')
        self.provenance_contract_version = self.PROVENANCE_CONTRACT_VERSION
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Las evaluaciones históricas no se pueden eliminar.')


class IntentoEntrenamiento(models.Model):
    sesion = models.ForeignKey(SesionEntrenamiento, on_delete=models.CASCADE, related_name='intentos')
    pregunta_ia = models.ForeignKey(PreguntaIA, on_delete=models.CASCADE, related_name='intentos')
    opcion_seleccionada = models.ForeignKey(OpcionRespuestaIA, on_delete=models.SET_NULL, null=True, blank=True)
    numero_intento = models.PositiveSmallIntegerField()
    es_correcta = models.BooleanField(default=False)
    pista_utilizada = models.BooleanField(default=False)
    ejemplo_utilizado = models.BooleanField(default=False)
    explicacion_mostrada = models.BooleanField(default=False)
    tiempo_respuesta_ms = models.PositiveIntegerField(null=True, blank=True)
    creado_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['creado_at']
        constraints = [
            models.UniqueConstraint(
                fields=['pregunta_ia', 'numero_intento'],
                name='unique_pregunta_ia_intento'
            )
        ]


class ProgresoDebilidad(models.Model):
    """
    Progreso detallado del estudiante para una debilidad específica.
    """
    NIVEL_CHOICES = [
        ('bajo', 'Bajo'),
        ('medio', 'Medio'),
        ('alto', 'Alto'),
    ]

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='progresos_debilidades'
    )
    debilidad = models.CharField(max_length=150)
    area = models.ForeignKey(
        Area,
        on_delete=models.CASCADE,
        related_name='progresos_debilidades'
    )
    intentos_totales = models.IntegerField(default=0)
    aciertos_totales = models.IntegerField(default=0)
    porcentaje_mejora = models.FloatField(
        default=0.0,
        help_text="Mejora porcentual de precisión reciente vs histórica"
    )
    precision_reciente = models.FloatField(
        default=0.0,
        help_text="Precisión de los últimos cinco intentos"
    )
    racha_actual = models.IntegerField(default=0)
    microvictorias = models.IntegerField(default=0)
    nivel_actual = models.CharField(
        max_length=20,
        choices=NIVEL_CHOICES,
        default='bajo'
    )
    historial_recuperacion = models.JSONField(
        default=list,
        help_text="Historial de intentos: [{'fecha': '...', 'es_correcta': bool, 'dificultad': '...'}]"
    )
    ultimo_entrenamiento = models.DateTimeField(auto_now=True)

    def calcular_precision(self):
        if self.intentos_totales == 0:
            return 0.0
        return (self.aciertos_totales / self.intentos_totales) * 100.0

    def registrar_intento(self, es_correcta, dificultad='media', tipo_error=None, origen='entrenamiento'):
        historial_anterior = list(self.historial_recuperacion or [])
        resultados_anteriores = [bool(item.get('es_correcta')) for item in historial_anterior[-5:]]
        precision_anterior = self.calcular_precision()

        self.intentos_totales += 1
        if es_correcta:
            self.aciertos_totales += 1
            self.racha_actual += 1
        else:
            self.racha_actual = 0

        self.historial_recuperacion = historial_anterior + [{
            'fecha': timezone.now().isoformat(),
            'es_correcta': bool(es_correcta),
            'dificultad': dificultad,
            'tipo_error': tipo_error,
            'origen': origen,
        }]
        resultados_recientes = resultados_anteriores + [bool(es_correcta)]
        self.precision_reciente = (
            sum(resultados_recientes) / len(resultados_recientes) * 100.0
            if resultados_recientes else 0.0
        )
        self.porcentaje_mejora = self.precision_reciente - precision_anterior
        if es_correcta and (self.racha_actual == 1 or self.precision_reciente >= 75.0):
            self.microvictorias += 1

        precision_nueva = self.calcular_precision()
        if precision_nueva >= 75.0 and self.intentos_totales >= 4:
            self.nivel_actual = 'alto'
        elif precision_nueva >= 45.0:
            self.nivel_actual = 'medio'
        else:
            self.nivel_actual = 'bajo'

        self.save()

    def __str__(self):
        return f"{self.usuario.username} - {self.debilidad} - Nivel {self.nivel_actual}"

    class Meta:
        verbose_name = 'Progreso de Debilidad'
        verbose_name_plural = 'Progresos de Debilidades'
        unique_together = ('usuario', 'debilidad')
