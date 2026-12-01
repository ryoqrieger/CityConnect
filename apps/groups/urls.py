from django.urls import path

from . import views

app_name = 'groups'

urlpatterns = [
    path('', views.group_list, name='list'),
    path('new/', views.create, name='create'),
    path('<int:group_id>/', views.detail, name='detail'),
    path('<int:group_id>/join/', views.join, name='join'),
    path('<int:group_id>/leave/', views.leave, name='leave'),
    path('<int:group_id>/post/', views.post_create, name='post_create'),
    path('post/<int:post_id>/comment/', views.comment_create, name='comment_create'),
    path('post/<int:post_id>/delete/', views.post_delete, name='post_delete'),
    path('comment/<int:comment_id>/delete/', views.comment_delete, name='comment_delete'),
]