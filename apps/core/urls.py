from django.urls import path

from . import views

app_name = 'core'

urlpatterns = [
    path('health/', views.health, name='health'),
    path('design-check/', views.design_check, name='design_check'),  # removed in Sprint 1
]