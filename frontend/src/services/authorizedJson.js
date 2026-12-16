export const REQUEST_TIMEOUT_MS = 15000;

const FORBIDDEN_MSG = 'No tienes autorización para ver esta información. Se requiere una membresía institucional válida.';
const TIMEOUT_MSG = 'El servidor tardó demasiado en responder. Intenta de nuevo.';
const NETWORK_MSG = 'No se pudo conectar con el servidor.';
const INVALID_MSG = 'El servidor devolvió una respuesta no válida. Intenta de nuevo más tarde.';

function createError(message, kind, status) {
    const err = new Error(message);
    err.kind = kind;
    if (status !== undefined) err.status = status;
    return err;
}

// Petición GET autenticada que devuelve JSON o lanza un Error con `kind`:
// 'timeout' | 'network' | 'forbidden' | 'server' | 'invalid'.
// El timeout cubre también la lectura del cuerpo, así que la interfaz nunca queda cargando indefinidamente.
export async function requestAuthorizedJson(url, {
    token,
    timeoutMs = REQUEST_TIMEOUT_MS,
    fetchImpl = globalThis.fetch,
} = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
        let res;
        try {
            res = await fetchImpl(url, {
                headers: { Authorization: `Bearer ${token}` },
                signal: controller.signal,
            });
        } catch (e) {
            throw e.name === 'AbortError'
                ? createError(TIMEOUT_MSG, 'timeout')
                : createError(NETWORK_MSG, 'network');
        }

        if (res.status === 403) {
            // El backend puede explicar la causa (p. ej. docente sin institución); si el cuerpo no es JSON, se usa el mensaje genérico.
            let body = null;
            try {
                body = await res.json();
            } catch (e) {
                if (e.name === 'AbortError') throw createError(TIMEOUT_MSG, 'timeout');
            }
            const message = typeof body?.error === 'string' && body.error ? body.error : FORBIDDEN_MSG;
            throw createError(message, 'forbidden', 403);
        }

        if (!res.ok) {
            throw createError(`El servidor respondió con un error (código ${res.status}).`, 'server', res.status);
        }

        try {
            return await res.json();
        } catch (e) {
            throw e.name === 'AbortError'
                ? createError(TIMEOUT_MSG, 'timeout')
                : createError(INVALID_MSG, 'invalid', res.status);
        }
    } finally {
        clearTimeout(timer);
    }
}
