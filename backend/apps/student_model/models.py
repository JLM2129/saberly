from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.preguntas.models import (
    Area,
    ERROR_DIAGNOSIS_CHOICES,
    OpcionRespuesta,
    Pregunta,
    PreguntaIA,
)


class StudentSkillState(models.Model):
    TREND_CHOICES = [
        ('improving', 'Mejorando'),
        ('stable', 'Estable'),
        ('declining', 'En descenso'),
        ('insufficient', 'Evidencia insuficiente'),
    ]

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='skill_states',
    )
    skill_key = models.CharField(max_length=200)
    skill_label = models.CharField(max_length=150)
    area = models.ForeignKey(
        Area,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='student_skill_states',
    )
    attempts_total = models.PositiveIntegerField(default=0)
    correct_total = models.PositiveIntegerField(default=0)
    historical_precision = models.FloatField(default=0)
    recent_precision = models.FloatField(default=0)
    mastery_score = models.FloatField(default=0)
    confidence_score = models.FloatField(default=0)
    average_difficulty = models.FloatField(null=True, blank=True)
    average_response_time_ms = models.FloatField(null=True, blank=True)
    aid_statistics = models.JSONField(default=dict, blank=True)
    calculation_details = models.JSONField(default=dict, blank=True)
    trend = models.CharField(max_length=20, choices=TREND_CHOICES, default='insufficient')
    last_exposure = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at', 'skill_label']
        constraints = [
            models.UniqueConstraint(
                fields=['student', 'skill_key'],
                name='unique_student_skill_state',
            ),
        ]

    def __str__(self):
        return f'{self.student_id} - {self.skill_label}'


class LearningObservation(models.Model):
    SOURCE_CHOICES = [
        ('simulacro', 'Simulacro'),
        ('entrenamiento', 'Entrenamiento'),
        ('flashcard', 'Flashcard'),
        ('juego', 'Juego'),
        ('transferencia', 'Transferencia'),
        ('otro', 'Otro'),
    ]
    AID_CHOICES = [
        ('none', 'Sin ayuda'),
        ('hint', 'Con pista'),
        ('example', 'Con ejemplo'),
        ('explanation', 'Después de explicación'),
        ('multiple', 'Con varias ayudas'),
    ]
    DIAGNOSIS_PROCESSING_CHOICES = [
        ('not_required', 'No requiere diagnóstico'),
        ('pending', 'Pendiente de procesamiento'),
        ('completed', 'Procesado'),
        ('failed', 'Falló; requiere recuperación'),
    ]

    skill_state = models.ForeignKey(
        StudentSkillState,
        on_delete=models.CASCADE,
        related_name='observations',
    )
    source_type = models.CharField(max_length=20, choices=SOURCE_CHOICES)
    detail_simulacro = models.OneToOneField(
        'simulacros.DetalleSimulacro',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='learning_observation',
    )
    training_attempt = models.OneToOneField(
        'preguntas.IntentoEntrenamiento',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='learning_observation',
    )
    source_reference = models.CharField(max_length=100, blank=True)
    activity_key = models.CharField(max_length=100)
    question = models.ForeignKey(
        Pregunta,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='learning_observations',
    )
    ai_question = models.ForeignKey(
        PreguntaIA,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='learning_observations',
    )
    is_correct = models.BooleanField()
    difficulty = models.CharField(max_length=20, choices=Pregunta.DIFICULTAD_CHOICES)
    response_time_ms = models.PositiveIntegerField(null=True, blank=True)
    aid_type = models.CharField(max_length=20, choices=AID_CHOICES, default='none')
    error_type = models.CharField(max_length=100, blank=True)
    observed_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    diagnosis_processing_status = models.CharField(
        max_length=20,
        choices=DIAGNOSIS_PROCESSING_CHOICES,
        default='not_required',
    )
    diagnosis_processing_attempts = models.PositiveSmallIntegerField(default=0)
    diagnosis_last_attempt_at = models.DateTimeField(null=True, blank=True)
    diagnosis_last_error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ['observed_at', 'id']
        indexes = [
            models.Index(fields=['skill_state', 'observed_at']),
            models.Index(fields=['source_type', 'activity_key']),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(diagnosis_processing_status__in=[
                    'not_required', 'pending', 'completed', 'failed',
                ]),
                name='learning_observation_diagnosis_processing_status_valid',
            ),
        ]

    def __str__(self):
        return f'{self.source_type} - {self.skill_state.skill_label} - {self.observed_at}'


class ErrorDiagnosis(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pendiente'),
        ('confirmed', 'Confirmada'),
        ('refuted', 'Refutada'),
    ]
    SOURCE_CHOICES = [
        ('validated_option_mapping', 'Mapeo validado de distractor'),
    ]

    observation = models.OneToOneField(
        LearningObservation,
        on_delete=models.CASCADE,
        related_name='error_diagnosis',
    )
    source_option = models.ForeignKey(
        OpcionRespuesta,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='error_diagnoses',
    )
    error_type = models.CharField(max_length=32, choices=ERROR_DIAGNOSIS_CHOICES)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    source = models.CharField(max_length=40, choices=SOURCE_CHOICES)
    justification = models.TextField()
    review_note = models.CharField(max_length=500, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_error_diagnoses',
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', 'id']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(error_type__in=[value for value, _ in ERROR_DIAGNOSIS_CHOICES]),
                name='error_diagnosis_type_in_taxonomy',
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=['pending', 'confirmed', 'refuted']),
                name='error_diagnosis_status_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(source='validated_option_mapping'),
                name='error_diagnosis_source_valid',
            ),
        ]

    def save(self, *args, **kwargs):
        allowed_types = {value for value, _ in ERROR_DIAGNOSIS_CHOICES}
        if self.error_type not in allowed_types:
            raise ValidationError({'error_type': 'La categoría no pertenece a la taxonomía permitida.'})
        if self.status not in {value for value, _ in self.STATUS_CHOICES}:
            raise ValidationError({'status': 'El estado del diagnóstico no es válido.'})
        if self.source not in {value for value, _ in self.SOURCE_CHOICES}:
            raise ValidationError({'source': 'La procedencia del diagnóstico no es válida.'})
        if not self.justification or not self.justification.strip():
            raise ValidationError({'justification': 'La justificación no puede estar vacía.'})
        self.justification = self.justification.strip()

        if self._state.adding:
            if not self.observation_id or not self.source_option_id:
                raise ValidationError('El diagnóstico requiere observación y distractor de origen.')
            observation = self.observation
            detail = observation.detail_simulacro
            option = self.source_option
            if (
                not detail
                or observation.source_type != 'simulacro'
                or observation.is_correct
                or observation.question_id != detail.pregunta_id
                or detail.opcion_seleccionada_id != option.id
                or option.pregunta_id != detail.pregunta_id
                or detail.es_correcta
                or option.es_correcta
                or not option.has_validated_diagnostic_mapping
                or option.diagnostic_error_type != self.error_type
                or option.diagnostic_rationale.strip() != self.justification
            ):
                raise ValidationError('El diagnóstico no coincide con el distractor y la respuesta observada.')
        else:
            previous = type(self).objects.filter(pk=self.pk).values(
                'observation_id', 'source_option_id', 'error_type', 'source', 'justification',
            ).first()
            if previous and any(previous[field] != getattr(self, field) for field in previous):
                raise ValidationError('La evidencia y procedencia de un diagnóstico son inmutables.')
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.get_error_type_display()} - {self.get_status_display()} - observation {self.observation_id}'


class ErrorDiagnosisReviewEvent(models.Model):
    diagnosis = models.ForeignKey(
        ErrorDiagnosis,
        on_delete=models.PROTECT,
        related_name='review_events',
    )
    previous_status = models.CharField(max_length=20, choices=ErrorDiagnosis.STATUS_CHOICES)
    new_status = models.CharField(max_length=20, choices=ErrorDiagnosis.STATUS_CHOICES)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='error_diagnosis_review_events',
    )
    reviewed_at = models.DateTimeField(auto_now_add=True)
    justification = models.CharField(max_length=500)

    class Meta:
        ordering = ['reviewed_at', 'id']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(previous_status__in=['pending', 'confirmed', 'refuted']),
                name='diagnosis_review_previous_status_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(new_status__in=['confirmed', 'refuted']),
                name='diagnosis_review_new_status_valid',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(previous_status='pending', new_status__in=['confirmed', 'refuted'])
                    | models.Q(previous_status='confirmed', new_status='refuted')
                    | models.Q(previous_status='refuted', new_status='confirmed')
                ),
                name='diagnosis_review_transition_valid',
            ),
            models.CheckConstraint(
                condition=~models.Q(justification=''),
                name='diagnosis_review_justification_nonempty',
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError('Los eventos de revisión son inmutables.')
        if not self.reviewer_id or not self.reviewer.is_authenticated:
            raise ValidationError({'reviewer': 'El evento requiere un revisor autenticado.'})
        if not self.justification or not self.justification.strip():
            raise ValidationError({'justification': 'La justificación no puede estar vacía.'})
        self.justification = self.justification.strip()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Los eventos de revisión no se pueden eliminar individualmente.')