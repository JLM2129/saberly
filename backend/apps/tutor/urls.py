from .views import (
    ExplicarPreguntaView, 
    GenerateFlashcardsView, 
    GenerateWeaknessFlashcardsView, 
    FlashcardListView,
    FlashcardDetailView,
    InteraccionTutorView,
    ObtenerDebilidadesView,
    IniciarEntrenamientoView,
    ResponderEntrenamientoView,
    PromocionarPreguntaIAView,
    PromocionarPreguntaInstitucionalView,
    PromocionarPreguntaImportadaView,
    EvaluarPreguntaGeneralView,
)
from django.urls import path

urlpatterns = [
    path('explicar/', ExplicarPreguntaView.as_view(), name='explicar_pregunta'),
    path('flashcards/generate/', GenerateFlashcardsView.as_view(), name='generate_flashcards'),
    path('flashcards/debilidades/', GenerateWeaknessFlashcardsView.as_view(), name='generate_weakness_flashcards'),
    path('flashcards/', FlashcardListView.as_view(), name='flashcard_list'),
    path('flashcards/<int:pk>/', FlashcardDetailView.as_view(), name='flashcard_detail'),
    path('interaccion/', InteraccionTutorView.as_view(), name='interaccion_tutor'),
    path('debilidades/', ObtenerDebilidadesView.as_view(), name='obtener_debilidades'),
    path('entrenamiento/iniciar/', IniciarEntrenamientoView.as_view(), name='iniciar_entrenamiento'),
    path('entrenamiento/responder/', ResponderEntrenamientoView.as_view(), name='responder_entrenamiento'),
    path('preguntas-ia/<int:pk>/promocionar/', PromocionarPreguntaIAView.as_view(), name='promocionar_pregunta_ia'),
    path('preguntas/<str:source_type>/<int:pk>/evaluar/', EvaluarPreguntaGeneralView.as_view(), name='evaluar_pregunta_general'),
    path('preguntas-institucionales/<int:pk>/promocionar/', PromocionarPreguntaInstitucionalView.as_view(), name='promocionar_pregunta_institucional'),
    path('preguntas-importadas/<int:pk>/promocionar/', PromocionarPreguntaImportadaView.as_view(), name='promocionar_pregunta_importada'),
]

