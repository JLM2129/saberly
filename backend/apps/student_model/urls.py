from django.urls import path

from .views import (
    ErrorDiagnosisListView,
    ErrorDiagnosisReviewView,
    StudentModelDetailView,
    StudentModelSummaryView,
)


urlpatterns = [
    path('', StudentModelSummaryView.as_view(), name='student-model-summary'),
    path('diagnoses/', ErrorDiagnosisListView.as_view(), name='student-model-diagnoses'),
    path('diagnoses/<int:pk>/review/', ErrorDiagnosisReviewView.as_view(), name='student-model-diagnosis-review'),
    path('<str:skill_key>/', StudentModelDetailView.as_view(), name='student-model-detail'),
]