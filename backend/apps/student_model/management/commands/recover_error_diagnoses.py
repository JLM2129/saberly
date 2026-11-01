from django.core.management.base import BaseCommand, CommandError

from apps.student_model.models import LearningObservation
from apps.student_model.services import StudentModelService


class Command(BaseCommand):
    help = 'Retry bounded processing of eligible official-answer diagnosis hypotheses.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=100)
        parser.add_argument('--max-attempts', type=int, default=5)
        parser.add_argument(
            '--force',
            action='store_true',
            help='Retry selected records regardless of their recorded attempt count.',
        )

    def handle(self, *args, **options):
        limit = options['limit']
        max_attempts = options['max_attempts']
        force = options['force']
        if limit < 1 or limit > 500:
            raise CommandError('--limit debe estar entre 1 y 500.')
        if max_attempts < 1:
            raise CommandError('--max-attempts debe ser mayor que cero.')

        observations = list(
            LearningObservation.objects.filter(
                source_type='simulacro',
                is_correct=False,
                detail_simulacro__isnull=False,
                detail_simulacro__opcion_seleccionada__diagnostic_mapping_validated=True,
                diagnosis_processing_status__in=['not_required', 'pending', 'failed'],
                error_diagnosis__isnull=True,
            )
            .select_related(
                'detail_simulacro__opcion_seleccionada',
                'detail_simulacro__pregunta',
            )
            .order_by('diagnosis_last_attempt_at', 'id')[:limit]
        )

        recovered = 0
        failed = 0
        for observation in observations:
            StudentModelService.retry_diagnosis_for_observation(
                observation,
                max_attempts=max_attempts,
                force=force,
            )
            observation.refresh_from_db(fields=['diagnosis_processing_status'])
            if observation.diagnosis_processing_status == 'completed':
                recovered += 1
            elif observation.diagnosis_processing_status == 'failed':
                failed += 1

        self.stdout.write(self.style.SUCCESS(
            f'Revisadas: {len(observations)}; recuperadas: {recovered}; '
            f'fallidas: {failed}; límite: {limit}; max_attempts: {max_attempts}; force: {force}.'
        ))
