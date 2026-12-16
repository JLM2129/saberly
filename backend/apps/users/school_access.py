from django.contrib.auth import get_user_model


def students_of_teacher(teacher):
    """
    Estudiantes que el docente puede consultar.

    La autoridad de acceso es la membresía institucional: el estudiante debe tener una
    membresía con rol `student` en una institución donde el docente tiene membresía.
    `User.school` es solo descriptivo y no concede ni niega acceso.
    Un docente sin membresía no ve a nadie.
    """
    institution_ids = list(teacher.institution_memberships.values_list('institution_id', flat=True))
    if not institution_ids:
        return get_user_model().objects.none()
    return get_user_model().objects.filter(
        institution_memberships__institution_id__in=institution_ids,
        institution_memberships__role='student',
        is_teacher=False,
        is_staff=False,
    ).distinct()


def teacher_can_access_student(teacher, student):
    return students_of_teacher(teacher).filter(pk=student.pk).exists()
