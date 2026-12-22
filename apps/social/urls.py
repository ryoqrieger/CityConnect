from django.urls import path

from . import views

app_name = 'social'

urlpatterns = [
    path('friends/', views.friends, name='friends'),
    path('friends/<int:user_id>/remove/', views.unfriend, name='unfriend'),
    path('requests/', views.manage_requests, name='manage_requests'),
    path('requests/sent/', views.sent_requests, name='sent_requests'),
    path('request/send/<int:user_id>/', views.send_request, name='send_request'),
    path('block/<int:user_id>/', views.block, name='block'),
    path('unblock/<int:user_id>/', views.unblock, name='unblock'),
    path('request/<int:request_id>/accept/', views.accept_request, name='accept_request'),
    path('request/<int:request_id>/decline/', views.decline_request, name='decline_request'),
    path('request/<int:request_id>/cancel/', views.cancel_request, name='cancel_request'),
]