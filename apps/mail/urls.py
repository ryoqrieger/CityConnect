from django.urls import path

from . import views

app_name = 'mail'

urlpatterns = [
    path('', views.index, name='index'),
    path('inbox/', views.inbox, name='inbox'),
    path('sent/', views.sent, name='sent'),
    path('bin/', views.bin_folder, name='bin'),
    path('bin/empty/', views.empty_bin, name='empty_bin'),
    path('bulk/<str:folder>/', views.bulk, name='bulk'),
    path('compose/', views.compose, name='compose'),
    path('<int:mail_id>/', views.read, name='read'),
    path('<int:mail_id>/delete/', views.delete, name='delete'),
    path('<int:mail_id>/unread/', views.mark_unread, name='mark_unread'),
    path('<int:mail_id>/restore/', views.restore, name='restore'),
    path('<int:mail_id>/purge/', views.purge, name='purge'),
]