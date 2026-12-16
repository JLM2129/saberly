from rest_framework import serializers
from .models import Simulacro, DetalleSimulacro
from apps.preguntas.serializers import PreguntaSerializer, PreguntaBlindSerializer
from apps.preguntas.services.question_lifecycle import accessible_official_questions

class DetalleSimulacroSerializer(serializers.ModelSerializer):
    class Meta:
        model = DetalleSimulacro
        fields = ['id', 'pregunta', 'opcion_seleccionada', 'es_correcta']

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        request = self.context.get('request')
        if request and not accessible_official_questions(request.user).filter(
            pk=instance.pregunta_id,
        ).exists():
            ret['pregunta'] = None
            ret['opcion_seleccionada'] = None
            ret.pop('es_correcta', None)
            return ret
        
        # Determine strictness based on parent Simulacro status
        # Note: optimizing this access (prefetching) is important for performance
        if instance.simulacro.completado:
            ret['pregunta'] = PreguntaSerializer(instance.pregunta, context=self.context).data
        else:
            ret['pregunta'] = PreguntaBlindSerializer(instance.pregunta, context=self.context).data
            # Also hide 'es_correcta' from the detail itself if you want to be extra safe,
            # but currently 'es_correcta' is 0/False until graded anyway?
            # Actually, 'es_correcta' in DetalleSimulacro is calculated at the end.
            # But the field exists. So it's fine.
            if 'es_correcta' in ret:
                ret.pop('es_correcta')
                
        return ret

class SimulacroSerializer(serializers.ModelSerializer):
    detalles = DetalleSimulacroSerializer(many=True, read_only=True)

    class Meta:
        model = Simulacro
        fields = ['id', 'fecha_inicio', 'fecha_fin', 'puntaje_total', 'tiempo_usado_segundos', 'completado', 'detalles']
