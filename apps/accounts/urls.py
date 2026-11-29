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
    path('neighborhoods/', views.neighborhoods_json, name='neighborhoods'),
]