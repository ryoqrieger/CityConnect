from django.urls import path

from . import views

app_name = 'messaging'

urlpatterns = [
    path('', views.inbox, name='inbox'),
    path('chat/<int:user_id>/', views.chat, name='chat'),
    path('chat/<int:user_id>/send/', views.send, name='send'),
    path('chat/<int:user_id>/poll/', views.poll, name='poll'),
    path('chat/<int:user_id>/older/', views.older, name='older'),
]