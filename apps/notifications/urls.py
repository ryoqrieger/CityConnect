from django.urls import path

from . import views

app_name = 'notifications'

urlpatterns = [
    path('', views.notification_list, name='list'),
    path('read-all/', views.read_all, name='read_all'),
    path('clear-read/', views.clear_read, name='clear_read'),
    path('<int:notification_id>/open/', views.open_notification, name='open'),
    path('<int:notification_id>/delete/', views.delete, name='delete'),
]