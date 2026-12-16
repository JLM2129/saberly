from rest_framework import permissions

class IsSchoolMember(permissions.BasePermission):
    """
    Permite el acceso a docentes. El alcance de datos de estudiantes se limita a la
    membresía institucional (ver school_access).
    El superusuario, content_admin e is_staff no obtienen acceso a datos privados de estudiantes.
    """
    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_teacher)


class IsSaberlyAdmin(permissions.BasePermission):
    """
    Permite el acceso solo a administradores funcionales de Saberly (Content Admin o Superuser).
    """
    def has_permission(self, request, view):
        user = request.user
        return bool(
            user and 
            user.is_authenticated and 
            (user.is_content_admin or user.is_superuser)
        )
