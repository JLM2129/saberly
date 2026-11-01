from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import ErrorDiagnosis, ErrorDiagnosisReviewEvent, StudentSkillState
from .services import StudentModelService


def _is_global_admin(user):
    return bool(user.is_staff or user.is_superuser or user.is_content_admin)


def _serialize_diagnosis(diagnosis, include_student_id=False):
    observation = diagnosis.observation
    question = observation.question or observation.ai_question
    error_label = diagnosis.get_error_type_display()
    status_messages = {
        'pending': f'Posible {error_label.lower()}; necesita más evidencia.',
        'confirmed': 'Hipótesis confirmada mediante revisión autorizada.',
        'refuted': 'La hipótesis no fue confirmada mediante revisión autorizada.',
    }
    data = {
        'id': diagnosis.id,
        'error_type': diagnosis.error_type,
        'error_type_label': error_label,
        'status': diagnosis.status,
        'status_label': diagnosis.get_status_display(),
        'student_message': status_messages[diagnosis.status],
        'source': diagnosis.source,
        'justification': diagnosis.justification,
        'observation_id': observation.id,
        'question': question.enunciado if question else None,
        'skill': observation.skill_state.skill_label,
        'review_note': diagnosis.review_note,
        'reviewed_at': diagnosis.reviewed_at,
        'created_at': diagnosis.created_at,
        'updated_at': diagnosis.updated_at,
        'review_history': [
            {
                'previous_status': event.previous_status,
                'new_status': event.new_status,
                'reviewer_id': event.reviewer_id,
                'reviewed_at': event.reviewed_at,
                'justification': event.justification,
            }
            for event in diagnosis.review_events.all()
        ],
    }
    if include_student_id:
        data['student_id'] = observation.skill_state.student_id
    return data


def _can_review_diagnosis(user, diagnosis):
    if _is_global_admin(user):
        return True
    if not user.is_teacher:
        return False
    teacher_school = (user.school or '').strip()
    student_school = (diagnosis.observation.skill_state.student.school or '').strip()
    return bool(teacher_school and student_school and teacher_school.casefold() == student_school.casefold())


class StudentModelSummaryView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        states = StudentSkillState.objects.filter(student=request.user).select_related('area')
        return Response([StudentModelService.serialize_state(state) for state in states])


class StudentModelDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, skill_key):
        state = StudentSkillState.objects.filter(
            student=request.user,
            skill_key=skill_key,
        ).select_related('area').first()
        if not state:
            return Response({'detail': 'Habilidad no encontrada.'}, status=404)
        return Response(StudentModelService.serialize_state(state))


class ErrorDiagnosisListView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        diagnoses = ErrorDiagnosis.objects.select_related(
            'observation__skill_state__student',
            'observation__question',
            'observation__ai_question',
        ).prefetch_related('review_events__reviewer')
        if _is_global_admin(request.user):
            include_student_id = True
        elif request.user.is_teacher:
            school = (request.user.school or '').strip()
            if not school:
                return Response([])
            diagnoses = diagnoses.filter(
                observation__skill_state__student__school__iexact=school,
            )
            include_student_id = True
        else:
            diagnoses = diagnoses.filter(observation__skill_state__student=request.user)
            include_student_id = False

        return Response([
            _serialize_diagnosis(diagnosis, include_student_id=include_student_id)
            for diagnosis in diagnoses
        ])


class ErrorDiagnosisReviewView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @transaction.atomic
    def patch(self, request, pk):
        diagnosis = ErrorDiagnosis.objects.select_for_update().select_related(
            'observation__skill_state__student',
        ).filter(pk=pk).first()
        if not diagnosis:
            return Response({'detail': 'Diagnóstico no encontrado.'}, status=404)

        user_model = get_user_model()
        reviewer = user_model.objects.select_for_update().filter(pk=request.user.pk).first()
        student = user_model.objects.select_for_update().filter(
            pk=diagnosis.observation.skill_state.student_id,
        ).first()
        if not reviewer or not student:
            return Response({'detail': 'Diagnóstico no encontrado.'}, status=404)
        diagnosis.observation.skill_state.student = student
        if not _can_review_diagnosis(reviewer, diagnosis):
            return Response({'detail': 'Diagnóstico no encontrado.'}, status=404)

        new_status = request.data.get('status')
        review_note = request.data.get('review_note')
        if new_status not in ('confirmed', 'refuted'):
            return Response(
                {'status': 'Solo se permite confirmar o refutar una hipótesis.'},
                status=400,
            )
        if not isinstance(review_note, str) or not review_note.strip() or len(review_note.strip()) > 500:
            return Response(
                {'review_note': 'Escribe una justificación de revisión de hasta 500 caracteres.'},
                status=400,
            )
        review_note = review_note.strip()

        if diagnosis.status == new_status:
            if (
                diagnosis.status == new_status
                and diagnosis.reviewed_by_id == reviewer.id
                and diagnosis.review_note == review_note
            ):
                return Response(_serialize_diagnosis(diagnosis, include_student_id=True))
            return Response({'detail': 'La hipótesis ya tiene ese estado; no se creó una transición.'}, status=409)

        allowed_transitions = {
            'pending': {'confirmed', 'refuted'},
            'confirmed': {'refuted'},
            'refuted': {'confirmed'},
        }
        previous_status = diagnosis.status
        if new_status not in allowed_transitions.get(previous_status, set()):
            return Response({'detail': 'La transición solicitada no está permitida.'}, status=409)

        reviewed_at = timezone.now()
        updated = ErrorDiagnosis.objects.filter(
            pk=diagnosis.pk,
            status=previous_status,
            updated_at=diagnosis.updated_at,
        ).update(
            status=new_status,
            review_note=review_note,
            reviewed_by=reviewer,
            reviewed_at=reviewed_at,
            updated_at=reviewed_at,
        )
        if updated != 1:
            return Response({'detail': 'La hipótesis cambió durante la revisión; vuelve a cargarla.'}, status=409)

        ErrorDiagnosisReviewEvent.objects.create(
            diagnosis=diagnosis,
            previous_status=previous_status,
            new_status=new_status,
            reviewer=reviewer,
            justification=review_note,
        )
        diagnosis.status = new_status
        diagnosis.review_note = review_note
        diagnosis.reviewed_by = reviewer
        diagnosis.reviewed_at = reviewed_at
        diagnosis.updated_at = reviewed_at
        return Response(_serialize_diagnosis(diagnosis, include_student_id=True))