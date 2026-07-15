from django.urls import path

from . import views

urlpatterns = [
    path('login/', views.login_view, name='login'),
    path('forgot-password/', views.forgot_password_view, name='forgot_password'),
    path('register/', views.register_view, name='register'),
    path('logout/', views.logout_view, name='logout'),
    path('profile/', views.profile_view, name='profile'),
    path('password-change/', views.password_change_view, name='password_change'),
    path('settings/', views.settings_view, name='settings'),
    # User management
    path('users/', views.user_list, name='user_list'),
    path('users/create/', views.user_create, name='user_create'),
    path('users/<int:pk>/edit/', views.user_edit, name='user_edit'),
    path('users/<int:pk>/delete/', views.user_delete, name='user_delete'),
    path('users/<int:pk>/toggle-active/', views.user_toggle_active, name='user_toggle_active'),
    path('users/<int:pk>/toggle-lock/', views.user_toggle_lock, name='user_toggle_lock'),
    path('users/<int:pk>/reset-password/', views.user_reset_password, name='user_reset_password'),
    # Email Center
    path('email-center/', views.email_center, name='email_center'),
    path('email-template/<int:pk>/edit/', views.email_template_edit, name='email_template_edit'),
    path('email-bulk-send/', views.email_bulk_send, name='email_bulk_send'),
]