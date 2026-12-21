from django.urls import path

from . import views

app_name = 'adminpanel'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('users/', views.users, name='users'),
    path('users/<int:user_id>/<slug:action>/', views.user_action, name='user_action'),
    path('reports/', views.reports, name='reports'),
    path('reports/<int:report_id>/', views.report_detail, name='report_detail'),
    path('groups/', views.content_list, {'kind': 'groups'}, name='groups'),
    path('events/', views.content_list, {'kind': 'events'}, name='events'),
    path('posts/', views.content_list, {'kind': 'posts'}, name='posts'),
    path('comments/', views.content_list, {'kind': 'comments'}, name='comments'),
    path('ratings/', views.content_list, {'kind': 'ratings'}, name='ratings'),
    path('ratings/<int:rater_id>/<int:ratee_id>/delete/', views.rating_delete, name='rating_delete'),
    path('activity/', views.activity_log, name='activity'),
    path('<slug:kind>/<int:pk>/delete/', views.content_delete, name='content_delete'),
]