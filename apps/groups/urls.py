from django.urls import path

from . import views

app_name = 'groups'

urlpatterns = [
    path('', views.group_list, name='list'),
    path('new/', views.create, name='create'),
    path('<int:group_id>/', views.detail, name='detail'),
    path('<int:group_id>/edit/', views.edit, name='edit'),
    path('<int:group_id>/delete/', views.delete, name='delete'),
    path('<int:group_id>/members/', views.members, name='members'),
    path('<int:group_id>/members/invite/', views.member_invite, name='member_invite'),
    path('<int:group_id>/members/invite/<int:user_id>/cancel/', views.invite_cancel, name='invite_cancel'),
    path('<int:group_id>/invitation/accept/', views.invite_accept, name='invite_accept'),
    path('<int:group_id>/invitation/decline/', views.invite_decline, name='invite_decline'),
    path('<int:group_id>/members/<int:user_id>/remove/', views.member_remove, name='member_remove'),
    path('<int:group_id>/members/<int:user_id>/role/', views.member_role, name='member_role'),
    path('<int:group_id>/members/<int:user_id>/handover/', views.hand_over, name='hand_over'),
    path('<int:group_id>/step-down/', views.step_down, name='step_down'),
    path('<int:group_id>/join/', views.join, name='join'),
    path('<int:group_id>/leave/', views.leave, name='leave'),
    path('<int:group_id>/post/', views.post_create, name='post_create'),
    path('post/<int:post_id>/comment/', views.comment_create, name='comment_create'),
    path('post/<int:post_id>/delete/', views.post_delete, name='post_delete'),
    path('comment/<int:comment_id>/delete/', views.comment_delete, name='comment_delete'),
]