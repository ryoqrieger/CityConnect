"""Root URL configuration. Each app owns its own urls.py and namespace."""
from django.urls import include, path

urlpatterns = [
    path('', include('apps.core.urls')),
    path('', include('apps.accounts.urls')),
    path('social/', include('apps.social.urls')),
    path('mail/', include('apps.mail.urls')),
    path('notifications/', include('apps.notifications.urls')),
    path('ratings/', include('apps.ratings.urls')),
    path('groups/', include('apps.groups.urls')),
    path('events/', include('apps.events.urls')),
    path('report/', include('apps.reports.urls')),
    path('admin-panel/', include('apps.adminpanel.urls')),
]