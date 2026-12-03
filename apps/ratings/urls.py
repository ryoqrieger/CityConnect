from django.urls import path

from . import views

app_name = 'ratings'

urlpatterns = [
    path('<int:user_id>/', views.rate, name='rate'),
    path('<int:user_id>/remove/', views.remove, name='remove'),
]