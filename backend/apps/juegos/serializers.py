from rest_framework import serializers
from .models import PartidaDesafio, Sala

class PartidaDesafioSerializer(serializers.ModelSerializer):
    class Meta:
        model = PartidaDesafio
        fields = [
            'id', 
            'usuario', 
            'tipo_juego',
            'puntaje_total', 
            'preguntas_correctas', 
            'preguntas_incorrectas', 
            'max_combo', 
            'fecha'
        ]
        read_only_fields = ['id', 'usuario', 'fecha']


class RankingPartidaSerializer(serializers.ModelSerializer):
    class Meta:
        model = PartidaDesafio
        fields = [
            'id',
            'tipo_juego',
            'puntaje_total',
            'preguntas_correctas',
            'preguntas_incorrectas',
            'max_combo',
            'fecha',
        ]
        read_only_fields = fields

class SalaSerializer(serializers.ModelSerializer):
    """Datos de una sala sin correos: los participantes se identifican con un alias
    (orden de entrada) y el solicitante recibe banderas `es_creador` / `es_yo`."""
    participantes = serializers.SerializerMethodField()
    es_creador = serializers.SerializerMethodField()

    class Meta:
        model = Sala
        fields = [
            'codigo', 'es_creador', 'num_jugadores_max',
            'areas', 'dificultad', 'num_preguntas',
            'estado', 'pregunta_actual_idx', 'participantes'
        ]

    def _solicitante_id(self):
        request = self.context.get('request')
        return getattr(getattr(request, 'user', None), 'id', None)

    def get_es_creador(self, sala):
        return sala.creador_id == self._solicitante_id()

    def get_participantes(self, sala):
        solicitante_id = self._solicitante_id()
        participantes = sala.participantes.order_by('id')
        return [
            {
                'id': p.id,
                'alias': f'Jugador {orden}',
                'es_creador': p.usuario_id == sala.creador_id,
                'es_yo': p.usuario_id == solicitante_id,
                'puntaje': p.puntaje,
                'listo': p.listo,
                'respondio_actual': p.respondio_actual,
                'bloqueado_hasta_pregunta': p.bloqueado_hasta_pregunta,
            }
            for orden, p in enumerate(participantes, start=1)
        ]
