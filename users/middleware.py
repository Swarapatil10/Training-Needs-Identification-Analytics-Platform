from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse
from django.contrib import messages

class RoleBasedAccessControlMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # 1. Bypass check if user is not authenticated
        if not request.user.is_authenticated:
            return self.get_response(request)

        # 2. Get current request path
        path = request.path

        # 3. List of paths that are always accessible
        # Note: we check prefix/exact match to allow static/media, django admin, logout, etc.
        try:
            logout_url = reverse('logout')
        except Exception:
            logout_url = '/logout/'

        try:
            password_change_url = reverse('password_change')
        except Exception:
            password_change_url = '/password-change/'

        try:
            profile_url = reverse('profile')
        except Exception:
            profile_url = '/profile/'

        try:
            login_url = reverse('login')
        except Exception:
            login_url = '/login/'

        public_prefixes = [
            
            logout_url,
            password_change_url,
            profile_url,
            '/notifications/',
            '/static/',
            '/media/',
            '/admin/',  # Django default admin site
        ]

        # Helper: check if path is in public prefixes
        is_public = any(path.startswith(prefix) for prefix in public_prefixes) or path == login_url or path == '/'

        if is_public:
            return self.get_response(request)

        # Get user role
        role = 'User'
        if request.user.is_superuser:
            role = 'Admin'
        elif hasattr(request.user, 'profile'):
            role = request.user.profile.role

        try:
            user_dashboard_path = reverse('user_dashboard')
        except Exception:
            user_dashboard_path = '/user/dashboard/'

        try:
            admin_dashboard_path = reverse('home')
        except Exception:
            admin_dashboard_path = '/home/'

        from dashboard.views import is_shop_head

        # 4. Role-based restrictions
        if role == 'User':
            # A User must NOT see admin functionality.
            # They are only allowed to see: User Dashboard, Profile, Password Change, Logout,
            # plus the Shop Head portal pages when the account is assigned to shops.
            if path.startswith('/shophead/') or path == '/upload/history/' or path.startswith('/upload/preview/') or path.startswith('/upload/download/'):
                if is_shop_head(request.user):
                    return self.get_response(request)
                else:
                    raise PermissionDenied("You are not authorized to access that page.")
            
            allowed_user_paths = [
                user_dashboard_path,
                '/user/tni-upload/',
                '/user/attendance-upload/',
                '/user/attendance/',
                '/user/employees/',
                '/user/reports/',
                '/attendance/template/',
                '/reports/generate/',
            ]
            allowed_user_prefixes = [
                '/reports/download/',
                '/reports/delete/',
                '/reports/view/',
            ]
            if path not in allowed_user_paths and not any(path.startswith(prefix) for prefix in allowed_user_prefixes):
                raise PermissionDenied("You are not authorized to access that page.")
        
        elif role == 'Admin':
            # An Admin should see administrative modules, NOT the user dashboard.
            if path == user_dashboard_path:
                messages.warning(request, "Admins cannot access the User Dashboard.")
                return redirect(admin_dashboard_path)

        return self.get_response(request)
