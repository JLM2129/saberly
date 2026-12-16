# Despliegue en Railway: variables y riesgos documentados

Este documento describe qué debe configurarse antes de cualquier despliegue del backend. No se ha desplegado nada ni se ha modificado ningún secreto real.

## Variables obligatorias en producción

El backend arranca en modo producción cuando `DJANGO_DEBUG` tiene cualquier valor distinto de `True`. Si falta una variable obligatoria, el arranque falla de forma explícita.

| Variable | Valor a establecer | Notas |
|---|---|---|
| `DJANGO_DEBUG` | `False` | Obligatorio en Railway. Si no se define, el valor por defecto es `False` (producción). Solo `runserver` y `test` activan desarrollo por defecto en `manage.py`. |
| `DJANGO_SECRET_KEY` | Cadena aleatoria de al menos 50 caracteres | No puede ser `django-insecure-change-me-please` ni la clave de ejemplo de `.env.example`. Generarla en el momento del despliegue y guardarla solo en Railway. |
| `DJANGO_ALLOWED_HOSTS` | Dominio público del backend en Railway, separado por comas | Marcador: `<dominio-backend>.up.railway.app`. Sin valor, el arranque falla. |
| `CORS_ALLOWED_ORIGINS` | Orígenes del frontend, separados por comas, con esquema | Marcador: `https://<dominio-frontend>`. En producción, si falta, no se permite ningún origen cruzado. Los orígenes locales solo se activan en modo desarrollo. |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Orígenes HTTPS con esquema, separados por comas | Marcador: `https://<dominio-backend>.up.railway.app`. Necesario si el panel de Django Admin se usa desde un origen distinto. |

Variables de HTTPS (opcionales, con valores seguros por defecto):

| Variable | Valor por defecto en producción | Notas |
|---|---|---|
| `DJANGO_BEHIND_PROXY` | `True` | Confía en `X-Forwarded-Proto` del proxy TLS de Railway. Poner `False` solo si se sirve sin proxy. |
| `DJANGO_SECURE_COOKIES` | `True` | Cookies de sesión y CSRF solo por HTTPS. Poner `False` únicamente para pruebas por HTTP local. |
| `DJANGO_SECURE_SSL_REDIRECT` | `False` | Activar (`True`) solo cuando el healthcheck de Railway responda correctamente, para evitar bucles de redirección. |
| `DJANGO_HSTS_SECONDS` | `0` | Recomendado empezar con `3600` tras confirmar HTTPS estable y subir gradualmente. |
| `DJANGO_HSTS_INCLUDE_SUBDOMAINS` | `False` | Activar solo cuando todos los subdominios sirvan HTTPS. |

Los dominios definitivos de producción de Saberly todavía no están definidos. Los marcadores anteriores deben sustituirse en el momento del despliegue.

## Verificación antes de desplegar

1. Con `DJANGO_DEBUG=False` y sin `DJANGO_SECRET_KEY`, el proceso debe terminar con código 1.
2. Con `DJANGO_DEBUG=False` y sin `DJANGO_ALLOWED_HOSTS`, el proceso debe terminar con código 1.
3. Con todas las variables válidas, `python manage.py check --deploy` debe revisarse. En la simulación local (clave aleatoria de prueba, `DJANGO_DEBUG=False`, hosts de prueba) aparecen 54 avisos (antes 56), clasificados así:

| Código | Cantidad | Área | Tratamiento |
|---|---|---|---|
| `drf_spectacular.W001` | 6 | Colisiones de nombres de enum y `operationId` en `estadisticas`, `preguntas/serializers.py`, `simulacros/views.py` | Preexistente, documentación OpenAPI. No bloquea staging. |
| `drf_spectacular.W002` | 46 | Errores de introspección de esquema en `estadisticas`, `juegos`, `preguntas`, `simulacros`, `student_model`, `tutor`, `users` | Preexistente, documentación OpenAPI. No bloquea staging. |
| `security.W004` | 1 | HSTS (`SECURE_HSTS_SECONDS=0`) | Activación opcional mediante `DJANGO_HSTS_SECONDS`, tras confirmar HTTPS estable. |
| `security.W008` | 1 | `SECURE_SSL_REDIRECT` | Activación opcional mediante `DJANGO_SECURE_SSL_REDIRECT`, tras comprobar el healthcheck. |

`security.W012` y `security.W016` quedan resueltos: las cookies de sesión y CSRF son seguras por defecto fuera de modo DEBUG. Ningún aviso se ha silenciado. Los `drf_spectacular` no son de seguridad.

## Matriz de riesgos de la fase 3.1C.2.24

| Riesgo | Prioridad | Evidencia | Corrección | Estado |
|---|---|---|---|---|
| Docente sin colegio veía datos globales en estadísticas (fuga entre instituciones) | Alta | Pruebas de `apps.estadisticas`, `test_multi_tenant_teacher_without_school_gets_no_cross_institution_data` | Respuesta 403 para no administradores sin colegio | Corregido |
| Eventos de auditoría de compartir y promoción no existían | Media | `RegistroAuditoriaPregunta` (`preguntas/models.py`), migración `0022`, pruebas de `test_phase_3122_hardening` | Registro append-only con actor, acción y detalle | Corregido (la evaluación de preguntas IA aún no registra auditoría) |
| Mensaje de error de JSON del proveedor podía registrar contenido crudo | Media | `apps/tutor/ai_service.py` `_extract_json`, prueba con `assertLogs` | `logger.warning` sin contenido de respuesta | Corregido |
| `print` de depuración en consultas de simulacros | Baja | `apps/simulacros/views.py` `get_queryset` | Eliminado | Corregido |
| Cookies de sesión y CSRF sin marca segura en producción | Alta | `check --deploy` W012/W016 | `SESSION_COOKIE_SECURE` y `CSRF_COOKIE_SECURE` por defecto fuera de DEBUG | Corregido en código; requiere HTTPS en Railway |
| HSTS y redirección SSL desactivados | Media | `check --deploy` W004/W008 | Variables `DJANGO_HSTS_SECONDS` y `DJANGO_SECURE_SSL_REDIRECT`, desactivadas por defecto | Pendiente de activación manual tras verificar HTTPS |
| Aislamiento de estadísticas basado en el texto `User.school`, no en `InstitutionMembership` | Media | `apps/estadisticas/views.py`, `_colegio_del_docente` y comparación `school__iexact` de estudiantes | El colegio del docente usa `User.school` y, si falta, su membresía. Los estudiantes siguen filtrándose por texto: migrar a membresías | Parcialmente mitigado; pendiente |
| Un administrador de contenido ve y actúa sobre todas las instituciones | Media | `IsSaberlyAdmin` en `apps/estadisticas/permissions.py` | Limitar y registrar cuentas con `is_content_admin` | Riesgo aceptado, ver sección de alcance |
| Institucionales publicadas propias visibles en el banco | Media | Sección de riesgo documentado | Revisar antes de ofrecer el banco a varias instituciones | Riesgo aceptado por el responsable |
| Autoasignación de `is_staff`, `is_superuser`, `is_content_admin` o `is_teacher` por API de perfil | Alta | `apps/users/serializers.py`: campos no incluidos o solo lectura | Sin cambios necesarios | Verificado |
| Alumno cambia su propio `school` para ver datos de otro colegio | Alta | `IsSchoolMember` exige `is_teacher=True`, campo solo lectura en perfil | Sin cambios necesarios | Verificado |

## Migraciones antes de desplegar (fase 3.1C.2.25)

- `preguntas.0010_revalidate_diagnostic_mappings` cambia datos: marca como no validados todos los mapeos de distractores validados. Su reversa es `noop`, así que no restaura el estado anterior. Requiere respaldo previo y revalidación posterior de los mapeos.
- `preguntas.0011_revalidate_mapping_constraint` añade restricciones más estrictas que pueden fallar con datos inconsistentes. Probar primero contra una copia de la base de staging.
- `preguntas.0022_registro_auditoria_pregunta` crea la tabla de auditoría append-only.
- Orden recomendado: respaldo, `migrate --plan`, `migrate` en staging, revisión de errores, después producción.
- Riesgo residual: la inmutabilidad de auditoría bloquea el ORM, pero no `bulk_create` ni SQL crudo.

## Verificación de privilegios

- `UserProfileSerializer` no expone `is_staff` ni `is_superuser`. `is_teacher` e `is_content_admin` son de solo lectura.
- Los roles solo cambian mediante Django Admin o comandos de administración.

## Riesgo documentado: exposición de institucionales publicadas propias

- Estado: riesgo aceptado por el responsable del proyecto. Pendiente de revisión.
- Descripción: `GET /api/preguntas/banco/` incluye las preguntas institucionales con `institutional_status='published'` de las instituciones a las que pertenece el usuario. Por tanto, un estudiante ve las preguntas publicadas de su propio colegio.
- Motivo de no cambiarlo: el banco institucional existente depende de este comportamiento. Restringirlo romperia la experiencia actual de estudiantes y docentes.
- Lo que sí está garantizado: las preguntas institucionales de otra escuela, las privadas (`draft`) y las no elegibles no aparecen en el banco.
- Condición de revisión: antes de ofrecer el banco a más de una institución en producción, decidir si las preguntas institucionales deben quedar solo para docentes.

## Fase 3.1C.2.26: membresía institucional como autoridad de acceso

- La autoridad de acceso docente-estudiante es `InstitutionMembership`. `User.school` es solo texto descriptivo y no concede acceso.
- Un docente accede a un estudiante solo si ambos tienen membresía en la misma institución y el estudiante tiene rol `student`. `InstitutionMembership` no tiene campo `is_active`, así que no hay membresías inactivas que tratar.
- Cambio de comportamiento: `content_admin` ya no accede a datos privados de estudiantes (`IsSchoolMember` solo concede acceso a superusuarios y docentes). Un `content_admin` que consultaba datos de estudiantes recibe 403. Su alcance se limita a gestionar contenido (`IsSaberlyAdmin`).
- `_is_global_admin` en `student_model` solo reconoce superusuarios.
- Límite de auditoría: el modelo bloquea `save`/`delete` sobre filas existentes, `update`, `delete`, `bulk_update` y `bulk_create`. No bloquea SQL crudo ni a superusuarios de PostgreSQL. Debe tratarse como límite de confianza, no como inmutabilidad absoluta.
- Antes de desplegar: `makemigrations --check` no detecta cambios pendientes. Las migraciones 0010 a 0022 siguen sujetas a la prueba previa en staging descrita arriba.

## Alcance del rol administrador (`IsSaberlyAdmin`)

- Las acciones de evaluar y promover preguntas están limitadas por rol, no por institución. Un docente recibe 403 y un administrador de contenido (`is_content_admin` o `is_superuser`) puede evaluar y promover preguntas de cualquier institución. `is_staff` ya no concede acceso funcional (fase 3.1C.2.25).
- Esto es intencional: la promoción al banco oficial es una función global de administración. Pero significa que un administrador ve y actúa sobre contenido de todos los colegios.
- Referencia: `backend/apps/estadisticas/permissions.py`, clase `IsSaberlyAdmin`.
- Recomendación antes de producción: limitar el número de cuentas con `is_content_admin` y registrar quién las tiene.
