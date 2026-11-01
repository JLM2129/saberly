import { OFF_QUESTIONS_DATA } from './questions_data';

const createClientSimulationId = () => {
    if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();

    const bytes = new Uint8Array(16);
    globalThis.crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = [...bytes].map(value => value.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
};

// Generar un simulacro localmente
export const generateLocalSimulacro = (tipo = '20%') => {
    const normalizedTipo = tipo.toUpperCase();

    // Mapeo de porcentajes al total de 278 preguntas (Mismo que en Backend)
    const TOTAL_BASE = 278;
    const mapping = {
        '100%': TOTAL_BASE,
        '80%': Math.floor(TOTAL_BASE * 0.8),
        '60%': Math.floor(TOTAL_BASE * 0.6),
        '40%': Math.floor(TOTAL_BASE * 0.4),
        '20%': Math.floor(TOTAL_BASE * 0.2),
    };

    let totalPreguntasTarget = mapping[normalizedTipo] || mapping['20%'];

    // Si no es un tipo de porcentaje, podria ser una materia especifica
    const isSubjectSpecific = !mapping[normalizedTipo];

    let areasToUse = [];
    if (isSubjectSpecific) {
        // Buscar materia especifica
        const subjectKey = tipo.toLowerCase().replace(' ', '_');
        const materia = OFF_QUESTIONS_DATA[subjectKey];
        if (materia) {
            areasToUse = [materia];
            // Para materias especificas, cargamos todas sus preguntas o un tope razonable
            totalPreguntasTarget = 100; // O el total de la materia si es menor
        } else {
            // Fallback a general
            areasToUse = Object.values(OFF_QUESTIONS_DATA);
        }
    } else {
        areasToUse = Object.values(OFF_QUESTIONS_DATA);
    }

    const numAreas = areasToUse.length;
    if (numAreas === 0) return null;

    const preguntasPorArea = Math.floor(totalPreguntasTarget / numAreas);
    let restante = totalPreguntasTarget % numAreas;

    const detalles = [];
    let questionCounter = 1;
    const uniqueKeys = new Set();

    areasToUse.forEach((area, index) => {
        const cantidadATomar = preguntasPorArea + (index === 0 ? restante : 0);

        const shuffleArray = (array) => {
            const arr = [...array];
            for (let i = arr.length - 1; i > 0; i--) {
                const j = Math.floor(Math.random() * (i + 1));
                [arr[i], arr[j]] = [arr[j], arr[i]];
            }
            return arr;
        };

        // Separar preguntas con imagen vs sin imagen para garantizar presencia equilibrada
        let poolConImagen = [];
        let poolSinImagen = [];

        area.contextos.forEach(ctx => {
            ctx.preguntas.forEach(p => {
                const item = {
                    ...p,
                    contexto_obj: {
                        contenido: ctx.contexto,
                        archivo: ctx.archivo
                    }
                };
                if (ctx.archivo || p.imagen_url) {
                    poolConImagen.push(item);
                } else {
                    poolSinImagen.push(item);
                }
            });
        });

        const conImgMezcladas = shuffleArray(poolConImagen);
        const sinImgMezcladas = shuffleArray(poolSinImagen);

        // Garantizar al menos 1/3 de preguntas con imagen por área si hay disponibles
        const cuotaImagen = Math.min(conImgMezcladas.length, Math.max(1, Math.floor(cantidadATomar * 0.35)));
        const seleccionConImg = conImgMezcladas.slice(0, cuotaImagen);
        const cuotaSinImagen = cantidadATomar - seleccionConImg.length;
        const seleccionSinImg = sinImgMezcladas.slice(0, cuotaSinImagen);

        const seleccionadas = shuffleArray([...seleccionConImg, ...seleccionSinImg]);

        seleccionadas.forEach(p => {
            const preguntaKey = `${p.enunciado}||${p.contexto_obj.contenido || ''}||${p.contexto_obj.archivo || ''}`;
            if (uniqueKeys.has(preguntaKey)) return;
            uniqueKeys.add(preguntaKey);

            const preguntaId = questionCounter++;
            detalles.push({
                id: preguntaId,
                pregunta: {
                    id: preguntaId,
                    enunciado: p.enunciado,
                    imagen_url: p.imagen_url,
                    area_nombre: area.nombre || 'General',
                    contexto: {
                        id: preguntaId,
                        contenido: p.contexto_obj.contenido,
                        archivo: p.contexto_obj.archivo
                    },
                    opciones: p.opciones.map((o, idx) => ({
                        id: idx + 1,
                        texto: o.texto,
                        es_correcta: o.es_correcta
                    }))
                },
                respuesta_usuario: null
            });
        });
    });

    // Barajar el resultado final para mezclar las áreas
    const shuffleArray = (array) => {
        const arr = [...array];
        for (let i = arr.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            [arr[i], arr[j]] = [arr[j], arr[i]];
        }
        return arr;
    };
    const detallesFinales = shuffleArray(detalles);

    return {
        id: 'local_' + Date.now(),
        client_simulation_id: createClientSimulationId(),
        tipo: tipo,
        fecha_creacion: new Date().toISOString(),
        completado: false,
        detalles: detallesFinales
    };
};

// Calificar un simulacro local
export const submitLocalSimulacro = (simulacro, respuestas) => {
    let correctasCount = 0;
    const total = simulacro.detalles.length;

    const detallesActualizados = simulacro.detalles.map(detalle => {
        const pId = detalle.pregunta.id;
        const respId = respuestas[pId];
        const opcionCorrecta = detalle.pregunta.opciones.find(o => o.es_correcta);
        const esCorrecta = respId === opcionCorrecta?.id;

        if (esCorrecta) correctasCount++;

        return {
            ...detalle,
            opcion_seleccionada: respId,
            es_correcta: esCorrecta
        };
    });

    const resultado = {
        ...simulacro,
        detalles: detallesActualizados,
        completado: true,
        fecha_finalizacion: new Date().toISOString(),
        puntaje: Math.round((correctasCount / total) * 100),
        correctas: correctasCount,
        total,
        es_offline: true,
        sincronizado: false, // Nuevo: para saber si está en el servidor
        usuario_email: localStorage.getItem('user_email') || 'offline_guest' // Guardamos quién lo hizo
    };

    // Guardar en localStorage para persistencia
    const historial = JSON.parse(localStorage.getItem('historial_offline') || '[]');
    historial.push(resultado);
    localStorage.setItem('historial_offline', JSON.stringify(historial));

    return resultado;
};

// Función para sincronizar pendientes
export const syncOfflineResults = async () => {
    // 1. Sincronizar Simulacros
    const historial = JSON.parse(localStorage.getItem('historial_offline') || '[]');
    const pendientes = historial.filter(r => !r.sincronizado);

    if (pendientes.length > 0) {
        for (const resultado of pendientes) {
            try {
                if (!resultado.client_simulation_id) {
                    resultado.client_simulation_id = createClientSimulationId();
                    localStorage.setItem('historial_offline', JSON.stringify(historial));
                }

                const response = await fetch(`${import.meta.env.VITE_API_URL}/simulacros/sincronizar_offline/`, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': `Bearer ${localStorage.getItem('access_token')}`
                    },
                    body: JSON.stringify(resultado)
                });

                if (response.ok) {
                    resultado.sincronizado = true;
                    localStorage.setItem('historial_offline', JSON.stringify(historial));
                }
            } catch (error) {
                console.error('Error sincronizando:', error);
                break; // Si falla uno (ej. sigue sin internet real), paramos
            }
        }
        localStorage.setItem('historial_offline', JSON.stringify(historial));
    }

    // 2. Sincronizar Partidas de Juegos
    const partidas = JSON.parse(localStorage.getItem('partidas_offline') || '[]');
    const pendientesPartidas = partidas.filter(p => !p.sincronizado);

    if (pendientesPartidas.length > 0) {
        try {
            const response = await fetch(`${import.meta.env.VITE_API_URL}/simulacros/sincronizar_partidas_offline/`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`
                },
                body: JSON.stringify(pendientesPartidas)
            });

            if (response.ok) {
                pendientesPartidas.forEach(p => p.sincronizado = true);
                localStorage.setItem('partidas_offline', JSON.stringify(partidas));
            }
        } catch (error) {
            console.error('Error sincronizando partidas offline:', error);
        }
    }
};

// Guardar partida localmente
export const savePartidaOffline = (partida) => {
    const partidas = JSON.parse(localStorage.getItem('partidas_offline') || '[]');
    const nuevaPartida = {
        ...partida,
        fecha: new Date().toISOString(),
        sincronizado: false,
        usuario_email: localStorage.getItem('user_email')
    };
    partidas.push(nuevaPartida);
    localStorage.setItem('partidas_offline', JSON.stringify(partidas));
    return nuevaPartida;
};
