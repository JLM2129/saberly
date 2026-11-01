# Modelo de aprendizaje del estudiante

Esta app agrega evidencia sin reemplazar `ProgresoDebilidad`. No inventa una taxonomía: las preguntas oficiales se agrupan por `SubArea` existente y, si no tienen subárea, por competencia dentro del área. Una pregunta IA reutiliza una subárea con nombre coincidente; si no la hay, usa un identificador de tema normalizado y acotado al área. Es una etiqueta operativa, no una habilidad curricular validada.

`LearningObservation` conserva cada respuesta y la relación al detalle de simulacro o intento de entrenamiento. `StudentSkillState` es una proyección recalculable por estudiante y clave. No se crean observaciones históricas automáticamente; el registro comienza con esta integración.

## Cálculos

La recencia decae con vida media de 60 días. Una respuesta incorrecta aporta cero al numerador, pero su recencia permanece en el denominador. Las correctas reciben un factor de ayuda: sin ayuda `1.0`, pista `0.85`, ejemplo `0.7`, explicación previa `0.55`, varias ayudas `0.6`. Dificultad ya no multiplica los aciertos de mastery.

```text
recency_i = 0.5 ** (age_days_i / 60)
mastery = 100 * sum(correct_i * aid_weight_i * recency_i) / sum(recency_i)
consistency = max(0, 1 - 4 * variance(binary_correctness))
```

La confianza es independiente de mastery: `100 * n/(n+6) * D * A * Q * (0.75 + 0.25 * consistency)`, donde `D = 0.65 + 0.35 * min(dificultades distintas/3, 1)`, `A = 0.7 + 0.3 * min(actividades distintas/3, 1)` y `Q` es autonomía media. Dificultad mide diversidad/calidad de evidencia, no convierte una respuesta correcta difícil en más de una respuesta correcta.

`evidence_status` se calcula por reglas discretas independientes del score de mastery: `insufficient` si hay menos de 4 observaciones, menos de 2 actividades o autonomía media menor a `0.55`; `strong` si hay al menos 20 observaciones, 4 actividades, 2 dificultades, autonomía `>= 0.85` y consistencia `>= 0.75`; `supported` si hay al menos 10 observaciones, 3 actividades, 2 dificultades, autonomía `>= 0.7` y consistencia `>= 0.5`; en otro caso es `emerging`. La etiqueta visible no constituye una recomendación.

La tendencia compara 4 observaciones previas con 4 recientes; requiere 8. Solo indica `improving` si el bloque previo tiene `<= 50%`, el reciente `>= 50%` y la diferencia es `>= 25` puntos; `declining` usa la regla inversa. Los demás patrones son `stable`. El tiempo se conserva y promedia, pero no modifica mastery ni confidence.

Entrenamiento usa las banderas existentes `pista_utilizada` y `ejemplo_utilizado`, que reflejan el estado enviado al responder; el frontend actual no garantiza que representen todas las ayudas que se abrieron antes. `explicacion_mostrada` no se considera ayuda previa porque el flujo actual la establece después de calificar. Simulacros no registran ayuda ni duración individual, así que se marcan sin ayuda y sin tiempo por pregunta.

Endpoints privados del usuario autenticado: `GET /api/estadisticas/student-model/` y `GET /api/estadisticas/student-model/<skill_key>/`. No reciben ID de estudiante. La migración de `student_model` crea únicamente tablas, claves e índices; no altera ni rellena datos históricos.

## Sincronización offline

Cada simulacro local conserva un UUID `client_simulation_id`, generado al crear la actividad. Los historiales pendientes anteriores reciben y guardan un UUID antes de su primer envío. El backend requiere el UUID y tiene una restricción única por usuario. Reintentar el mismo UUID reutiliza el simulacro, no vuelve a crear detalles y reprocesa detalles existentes para reparar observaciones ausentes. Alta, detalles y observaciones quedan en una transacción. UUID iguales de usuarios distintos no colisionan.

## Hipótesis diagnósticas

Una observación de respuesta incorrecta no se convierte automáticamente en causa. `ErrorDiagnosis` se crea solo cuando una opción oficial incorrecta tiene categoría, justificación y validación atribuible. La validación exige una cuenta staff autenticada, identidad, fecha y una huella SHA-256 del contenido validado. Cambiar pregunta, corrección, categoría o justificación invalida la aprobación; los cambios por `QuerySet.update()` también la invalidan y el servicio rechaza huellas obsoletas. Los cambios ordinarios como editar el orden o el texto visible del distractor no invalidan la aprobación. La constraint de base de datos impone categoría permitida, opción incorrecta, justificación y metadata de validador. Las aprobaciones antiguas sin identidad se invalidan en la migración para que sean revalidadas explícitamente.

La relación OneToOne con `LearningObservation` hace idempotente la hipótesis. Nace siempre `pending`; solo un docente del mismo colegio o un administrador global puede revisarla con una nota obligatoria. Las transiciones son `pending -> confirmed|refuted` y, para corregir una decisión, `confirmed <-> refuted`. Cada transición crea `ErrorDiagnosisReviewEvent`, con estado anterior/nuevo, autor, fecha y justificación; los eventos no se editan ni borran por la API normal. PostgreSQL serializa revisiones con `select_for_update`; además, un compare-and-swap por estado y `updated_at` rechaza escrituras obsoletas. SQLite no implementa bloqueos de fila equivalentes, por lo que la prueba SQLite solo verifica el compare-and-swap y no certifica concurrencia PostgreSQL.

Taxonomía inicial: `conceptual` (comprensión del concepto), `interpretation` (lectura de texto/datos), `procedure_calculation` (procedimiento o cálculo), `concept_confusion` (confusión entre conceptos), `attention` (solo con mapeo explícito validado) y `unknown` (causa no determinada; no se asigna automáticamente).

Sin mapeo válido no se crea `ErrorDiagnosis`; la respuesta incorrecta y su opción permanecen en la observación/origen, sin etiqueta causal. Las opciones de preguntas IA no tienen mapeos validados, así que no producen hipótesis estructuradas. Se eliminó la llamada automática al clasificador generativo después de una respuesta incorrecta de entrenamiento: `ProgresoDebilidad` conserva contadores e historial, pero esos intentos nuevos quedan sin `tipo_error`. La interacción explícita del endpoint de tutor permanece separada y no produce diagnósticos estructurados. No se usa confianza subjetiva del estudiante porque el flujo no la captura.

Endpoints: `GET /api/estadisticas/student-model/diagnoses/` lista diagnósticos propios al estudiante y del mismo colegio al docente autorizado; `PATCH /api/estadisticas/student-model/diagnoses/<id>/review/` acepta únicamente `status=confirmed|refuted` y `review_note`. Se eligió API y no una nueva sección visual: el flujo existente no tiene pantalla de revisión docente y mostrar hipótesis pendientes sin ese contexto podría presentarlas como hechos.

Las respuestas oficiales mantienen `diagnosis_processing_status`, contador de intentos, fecha y último error. Si el diagnóstico falla, la respuesta y la observación se conservan; no se reintenta silenciosamente al repetir el sync. Operación de recuperación manual, acotada a 100 observaciones por ejecución y 5 intentos registrados por defecto:

```text
python manage.py recover_error_diagnoses --limit 100 --max-attempts 5
```

Para superar explícitamente el límite después de investigar el error:

```text
python manage.py recover_error_diagnoses --limit 100 --max-attempts 5 --force
```

El comando solo imprime conteos, reprocesa observaciones oficiales fallidas/pendientes o aún no requeridas que tengan actualmente un distractor validado y no tengan diagnóstico, y nunca vuelve a contar la respuesta ni actualiza `StudentSkillState`.