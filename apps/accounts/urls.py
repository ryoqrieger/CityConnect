from django.urls import path

from . import views

app_name = 'accounts'

urlpatterns = [
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('signup/', views.signup, name='signup'),
    path('signup/verify/', views.verify_signup, name='verify_signup'),
    path('signup/resend/', views.resend_signup_code, name='resend_signup_code'),
    path('profile/', views.profile, name='profile'),
    path('profile/edit/', views.edit_profile, name='edit_profile'),
    path('profile/photo/remove/', views.remove_avatar, name='remove_avatar'),
    path('profile/<int:user_id>/', views.profile, name='user_profile'),
    path('avatar/<int:user_id>/', views.avatar, name='avatar'),
    path('find-people/', views.similar_interests, name='similar_interests'),
    path('forgot-password/', views.forgot_password, name='forgot_password'),
    path('reset-password/<str:token>/', views.reset_password, name='reset_password'),
    path('change-password/', views.change_password, name='change_password'),
    path('privacy/', views.privacy, name='privacy'),
    path('neighborhoods/', views.neighborhoods_json, name='neighborhoods'),
]