from django.urls import path

from . import views

app_name = 'social'

urlpatterns = [
    path('request/send/<int:user_id>/', views.send_request, name='send_request'),
]