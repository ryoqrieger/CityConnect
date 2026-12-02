from django.urls import path

from . import views

app_name = 'mail'

urlpatterns = [
    path('', views.index, name='index'),
    path('inbox/', views.inbox, name='inbox'),
    path('sent/', views.sent, name='sent'),
    path('compose/', views.compose, name='compose'),
    path('<int:mail_id>/', views.read, name='read'),
]