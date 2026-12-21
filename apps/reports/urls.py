from django.urls import path

from . import views

app_name = 'reports'

urlpatterns = [
    path('<slug:kind>/<int:target_id>/', views.report, name='report'),
]