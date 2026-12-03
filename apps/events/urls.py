from django.urls import path

from . import views

app_name = 'events'

urlpatterns = [
    path('', views.event_list, name='list'),
    path('new/<int:group_id>/', views.create, name='create'),
    path('<int:event_id>/', views.detail, name='detail'),
    path('<int:event_id>/edit/', views.edit, name='edit'),
    path('<int:event_id>/delete/', views.delete, name='delete'),
    path('<int:event_id>/join/', views.join, name='join'),
    path('<int:event_id>/leave/', views.leave, name='leave'),
]