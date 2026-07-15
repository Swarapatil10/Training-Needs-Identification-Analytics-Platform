from django.contrib import admin
from django.urls import path
from django.urls import include

from django.shortcuts import redirect

from django.conf import settings
from django.conf.urls.static import static

# ROOT REDIRECT

def root_redirect(request):
    # If user is authenticated send to appropriate dashboard, otherwise to login
    try:
        if request.user.is_authenticated:
            role = 'User'
            if hasattr(request.user, 'profile'):
                role = request.user.profile.role
            if role == 'Admin':
                return redirect('dashboard')
            elif role == 'Shop Head':
                return redirect('shophead_dashboard')
            else:
                return redirect('user_dashboard')
    except Exception:
        pass
    return redirect('login')


urlpatterns = [

    # ROOT URL

    path(
        '',
        root_redirect
    ),

    # ADMIN

    path(
        'admin/',
        admin.site.urls
    ),
    # AUTHENTICATION URLs (login, logout, password change, etc.)
    path(
        'accounts/',
        include('django.contrib.auth.urls')
    ),
    # DASHBOARD APP URLS

    path(
        '',
        include('dashboard.urls')
    ),

    # USERS APP URLS

    path(
        '',
        include('users.urls')
    ),
    path(
        'communications/',
        include('communications.urls')
    ),

]

# MEDIA FILES

urlpatterns += static(

    settings.MEDIA_URL,

    document_root=settings.MEDIA_ROOT

)