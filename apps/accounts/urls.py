from django.urls import path

from . import account_views, views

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
    path('settings/', account_views.settings_hub, name='settings'),
    path('settings/email/', account_views.change_email, name='change_email'),
    path('settings/email/verify/', account_views.verify_email_change, name='verify_email_change'),
    path('settings/email/resend/', account_views.resend_email_code, name='resend_email_code'),
    path('settings/email/cancel/', account_views.cancel_email_change, name='cancel_email_change'),
    path('settings/sign-out-everywhere/', account_views.sign_out_everywhere, name='sign_out_everywhere'),
    path('settings/download/', account_views.download_data, name='download_data'),
    path('settings/delete/', account_views.delete_account, name='delete_account'),
    path('neighborhoods/', views.neighborhoods_json, name='neighborhoods'),
]