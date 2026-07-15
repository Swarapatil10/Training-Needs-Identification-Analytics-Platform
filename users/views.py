# pyrefly: ignore [missing-import]
import random
import string

from datetime import timedelta

from django.contrib import messages
# pyrefly: ignore [missing-import]
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
# pyrefly: ignore [missing-import]
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.models import User
from django.db.models import Q
from communications.services import send_platform_message
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from dashboard.models import PSA, Shop, Notification, SystemAuditLog
from .forms import ProfileForm, RegisterForm, EnterprisePasswordChangeForm
from .forms import UserCreateForm, UserEditForm, UserResetPasswordForm, EmailTemplateForm
from .models import UserProfile, EmailTemplate, SecurityAlertLog
from django.core.paginator import Paginator
from communications.services import send_platform_message
from django.shortcuts import get_object_or_404
from django.core.mail import send_mail


def is_admin(user):
    try:
        return user.is_superuser or (hasattr(user, 'profile') and user.profile.role == 'Admin')
    except Exception:
        return False


def can_manage_users(user):
    try:
        return user.is_superuser or (hasattr(user, 'profile') and user.profile.role == 'Admin')
    except Exception:
        return False


def _send_templated_email(user, template_type, context=None, recipient=None):
    if not user:
        return None
    template = EmailTemplate.get_template(template_type)
    context = context or {}
    
    from users.models import UserProfile
    profile = getattr(user, 'profile', None) or UserProfile.objects.filter(user=user).first()
    
    payload = {
        'name': f"{getattr(user, 'first_name', '')} {getattr(user, 'last_name', '')}".strip() or user.username,
        'username': user.username,
        'email': user.email,
        'employee_id': getattr(profile, 'employee_id', '') or '',
        'shop': '',
        'role': getattr(profile, 'role', 'User') or 'User',
        'password': '',
        'login_url': 'http://127.0.0.1:8000/login/',
        'previous_shop': '',
        'new_shop': '',
        'remarks': '',
    }
    payload.update(context)
    subject = template.subject.format(**payload)
    body = template.body.format(**payload)
    send_mail(subject, body, None, [recipient or user.email], fail_silently=False)
    return subject, body


def _notify_user(user, title, message, link=''):
    if not user:
        return None
    return Notification.objects.create(
        user=user,
        title=title,
        message=message,
        link=link,
        notification_type='Account Lifecycle',
    )


def _log_audit(user, action, description, request=None, shop=None, old_value='', new_value=''):
    actor = None
    if request is not None:
        actor = getattr(request, 'user', None)
        if actor is not None and getattr(actor, 'is_anonymous', False):
            actor = None
    if actor is None:
        actor = user

    return SystemAuditLog.objects.create(
        user=actor if getattr(actor, 'pk', None) is not None else None,
        username_str=getattr(actor, 'get_full_name', lambda: '')() or getattr(actor, 'username', ''),
        role=getattr(getattr(actor, 'profile', None), 'role', '') or 'User',
        shop=shop,
        shop_str=getattr(shop, 'name', '') if shop else '',
        module='User Management',
        action=action,
        description=description,
        old_value=old_value,
        new_value=new_value,
        ip_address=request.META.get('REMOTE_ADDR') if request else None,
    )


def login_view(request):
    if request.user.is_authenticated:
        role = 'User'
        if hasattr(request.user, 'profile'):
            role = request.user.profile.role
        if role == 'Admin' or request.user.is_superuser:
            return redirect('dashboard')
        elif role == 'Shop Head':
            return redirect('shophead_dashboard')
        else:
            return redirect('user_dashboard')

    error = None
    next_url = request.GET.get('next', '') or request.POST.get('next', '')
    login_type = request.POST.get('login_type') or request.GET.get('type')
    if not login_type:
        username = request.POST.get('username', '').strip()
        if username:
            try:
                user_obj = User.objects.filter(email__iexact=username).first() or User.objects.filter(username=username).first()
                if user_obj:
                    role = getattr(getattr(user_obj, 'profile', None), 'role', 'User') or 'User'
                    if user_obj.is_superuser or role == 'Admin':
                        login_type = 'Admin'
                    else:
                        login_type = 'User'
                else:
                    login_type = 'Admin'
            except Exception:
                login_type = 'Admin'
        else:
            login_type = 'Admin'

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password')
        remember_me = request.POST.get('remember_me') == 'on'
        user = None
        if username:
            try:
                user_obj = User.objects.get(email__iexact=username)
                user = authenticate(request, username=user_obj.username, password=password)
            except User.DoesNotExist:
                user = authenticate(request, username=username, password=password)
        
        if user is not None:
            profile = getattr(user, 'profile', None)
            role = profile.role if profile else 'User'

            # Enforce Role-Based Authentication
            if login_type == 'Admin' and not (user.is_superuser or role == 'Admin'):
                error = "You are not authorized to login as Admin."
                # Log unauthorized login attempt
                x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
                ip = x_forwarded_for.split(',')[0] if x_forwarded_for else request.META.get('REMOTE_ADDR')
                user_agent = request.META.get('HTTP_USER_AGENT', '')
                from users.models import SecurityAlertLog
                SecurityAlertLog.objects.create(
                    username=user.username,
                    action=SecurityAlertLog.ACTION_LOGIN_FAILED,
                    ip_address=ip,
                    user_agent=user_agent,
                    reason='Unauthorized admin login attempt (User role)'
                )
                return render(request, 'login.html', {'error': error, 'next': next_url, 'login_type': login_type})

            elif login_type == 'User' and (user.is_superuser or role == 'Admin'):
                error = "You are not authorized to login as User."
                # Log unauthorized login attempt
                x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
                ip = x_forwarded_for.split(',')[0] if x_forwarded_for else request.META.get('REMOTE_ADDR')
                user_agent = request.META.get('HTTP_USER_AGENT', '')
                from users.models import SecurityAlertLog
                SecurityAlertLog.objects.create(
                    username=user.username,
                    action=SecurityAlertLog.ACTION_LOGIN_FAILED,
                    ip_address=ip,
                    user_agent=user_agent,
                    reason='Unauthorized user login attempt (Admin role)'
                )
                return render(request, 'login.html', {'error': error, 'next': next_url, 'login_type': login_type})

            if profile and profile.is_locked and not profile.user.is_superuser:
                x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
                ip = x_forwarded_for.split(',')[0] if x_forwarded_for else request.META.get('REMOTE_ADDR')
                user_agent = request.META.get('HTTP_USER_AGENT', '')

                from users.models import SecurityAlertLog
                SecurityAlertLog.objects.create(
                    username=username or '',
                    action=SecurityAlertLog.ACTION_LOCKED_LOGIN_ATTEMPT,
                    ip_address=ip,
                    user_agent=user_agent,
                    reason='Locked account login attempt'
                )

                from dashboard.models import Notification
                Notification.objects.create(
                    user=None,
                    title="Locked Account Login Attempt",
                    message=f"Login attempt on locked account '{username}' from IP {ip}."
                )
                error = 'Your account has been locked. Please contact Admin.'
            else:
                if profile:
                    profile.failed_login_count = 0
                    profile.last_login_at = timezone.now()
                    profile.save(update_fields=['failed_login_count', 'last_login_at'])
                login(request, user)
                if not remember_me:
                    request.session.set_expiry(0)
                else:
                    request.session.set_expiry(60 * 60 * 8)
                from users.models import SecurityAlertLog
                SecurityAlertLog.objects.create(
                    username=user.username,
                    action=SecurityAlertLog.ACTION_LOGIN_SUCCESS,
                    ip_address=request.META.get('REMOTE_ADDR'),
                    user_agent=request.META.get('HTTP_USER_AGENT', ''),
                    reason='Successful login'
                )
                from dashboard.models import Notification
                Notification.objects.create(
                    user=None,
                    title='New Login',
                    message=f"User '{user.username}' logged in successfully."
                )
                profile = getattr(user, 'profile', None)
                if profile and profile.must_change_password:
                    messages.info(request, 'Please update your temporary password before continuing.')
                    return redirect('password_change')
                if url_has_allowed_host_and_scheme(next_url, allowed_hosts=None):
                    return redirect(next_url)
                if is_admin(user):
                    return redirect('dashboard')
                elif role == 'Shop Head':
                    return redirect('shophead_dashboard')
                else:
                    return redirect('user_dashboard')
        else:
            x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
            ip = x_forwarded_for.split(',')[0] if x_forwarded_for else request.META.get('REMOTE_ADDR')
            user_agent = request.META.get('HTTP_USER_AGENT', '')

            if username:
                try:
                    existing_user = User.objects.get(username=username)
                    profile = getattr(existing_user, 'profile', None)
                    if profile is not None:
                        profile.failed_login_count = (profile.failed_login_count or 0) + 1
                        profile.last_failed_login = timezone.now()
                        if profile.failed_login_count >= 5 and not existing_user.is_superuser:
                            profile.is_locked = True
                            profile.save(update_fields=['failed_login_count', 'last_failed_login', 'is_locked'])
                            from dashboard.models import Notification
                            Notification.objects.create(
                                user=None,
                                title="Account Locked",
                                message=f"Account '{username}' was locked after 5 failed login attempts from IP {ip}."
                            )
                            from users.models import SecurityAlertLog
                            SecurityAlertLog.objects.create(
                                username=username or '',
                                action=SecurityAlertLog.ACTION_ACCOUNT_LOCKED,
                                ip_address=ip,
                                user_agent=user_agent,
                                reason='Account locked after repeated failures'
                            )
                            error = 'Your account has been locked. Please contact Admin.'
                            return render(request, 'login.html', {'error': error, 'next': next_url, 'login_type': login_type})
                        profile.save(update_fields=['failed_login_count', 'last_failed_login'])
                except User.DoesNotExist:
                    pass

            from users.models import SecurityAlertLog
            SecurityAlertLog.objects.create(
                username=username or '',
                action=SecurityAlertLog.ACTION_LOGIN_FAILED,
                ip_address=ip,
                user_agent=user_agent,
                reason='Invalid username or password'
            )

            from dashboard.models import Notification
            Notification.objects.create(
                user=None,
                title="Failed Login Attempt",
                message=f"Failed login attempt for username '{username}' from IP {ip}."
            )
            error = 'Invalid username or password'
    return render(request, 'login.html', {'error': error, 'next': next_url, 'login_type': login_type})


def register_view(request):
    error = None
    success = None
    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            form.save()
            success = 'Account created successfully. Please login.'
            form = RegisterForm()
        else:
            error = 'Please fix the errors below.'
    else:
        form = RegisterForm()
    return render(request, 'register.html', {'form': form, 'error': error, 'success': success})


@login_required(login_url='login')
def logout_view(request):
    profile = getattr(request.user, 'profile', None)
    if profile is not None:
        profile.last_logout_at = timezone.now()
        profile.save(update_fields=['last_logout_at'])
    from users.models import SecurityAlertLog
    SecurityAlertLog.objects.create(
        username=request.user.username,
        action=SecurityAlertLog.ACTION_LOGOUT,
        ip_address=request.META.get('REMOTE_ADDR'),
        user_agent=request.META.get('HTTP_USER_AGENT', ''),
        reason='Logout'
    )
    logout(request)
    request.session.flush()
    response = redirect('login')
    response.delete_cookie('sessionid')
    return response


@login_required(login_url='login')
def profile_view(request):
    role = 'User'
    if hasattr(request.user, 'profile'):
        role = request.user.profile.role

    employee = getattr(request.user, 'employee_profile', None)
    
    from .forms import UserProfileEditForm, EnterprisePasswordChangeForm
    
    profile_form = UserProfileEditForm(request.user, request.POST if request.method == 'POST' and 'save_profile' in request.POST else None)
    password_form = EnterprisePasswordChangeForm(request.user, request.POST if request.method == 'POST' and 'update_password' in request.POST else None)

    if request.method == 'POST':
        if 'save_profile' in request.POST:
            if profile_form.is_valid():
                profile_form.save()
                from dashboard.models import Notification
                Notification.objects.create(
                    user=request.user,
                    title='Profile Updated',
                    message='Your profile information was updated successfully.',
                    notification_type='Profile'
                )
                messages.success(request, 'Profile updated successfully.')
                return redirect('profile')
        elif 'update_password' in request.POST:
            if role != 'User':
                if password_form.is_valid():
                    user = request.user
                    user.set_password(password_form.cleaned_data['new_password'])
                    user.save()
                    profile = getattr(user, 'profile', None)
                    if profile is not None:
                        profile.must_change_password = False
                        profile.password_changed_at = timezone.now()
                        profile.save(update_fields=['must_change_password', 'password_changed_at'])
                    messages.success(request, 'Password updated successfully.')
                    return redirect('profile')

    # Re-initialize forms if they are not POSTed or bound to display initial values
    if not profile_form.is_bound:
        profile_form = UserProfileEditForm(request.user)
    if not password_form.is_bound:
        password_form = EnterprisePasswordChangeForm(request.user)

    return render(request, 'profile.html', {
        'profile_form': profile_form,
        'password_form': password_form,
        'employee': employee,
        'role': role,
    })


@login_required(login_url='login')
def settings_view(request):
    return render(request, 'settings.html')


@login_required(login_url='login')
def user_list(request):
    if not can_manage_users(request.user):
        messages.error(request, 'Permission denied.')
        return redirect('dashboard')
    
    role = request.GET.get('role', '')
    status = request.GET.get('status', '')
    shop_id = request.GET.get('shop', '')
    
    users = User.objects.all().select_related('profile').order_by('username')
    
    if role:
        users = users.filter(profile__role=role)
    if status == 'active':
        users = users.filter(is_active=True)
    elif status == 'inactive':
        users = users.filter(is_active=False)
    if shop_id:
        users = users.filter(profile__assigned_shops__id=shop_id)
        
    paginator = Paginator(users, 25)
    page_obj = paginator.get_page(request.GET.get('page', 1))
    
    context = {
        'page_title': 'User Management',
        'page_subtitle': 'Create and manage TNI portal users',
        'users': page_obj,
        'selected_role': role,
        'selected_status': status,
        'selected_shop': shop_id,
        'shops': Shop.objects.all().order_by('name'),
    }
    return render(request, 'users/list.html', context)


@login_required(login_url='login')
def user_create(request):
    if not can_manage_users(request.user):
        messages.error(request, 'Permission denied.')
        return redirect('dashboard')
        
    if request.method == 'POST':
        form = UserCreateForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            user.set_password(form.cleaned_data['password'])
            user.save()
            form.save()
            
            # Send welcome email using _send_templated_email
            try:
                _send_templated_email(
                    user=user,
                    template_type='Welcome Email',
                    context={'password': form.cleaned_data['password']},
                    recipient=user.email
                )
            except Exception:
                pass
            
            # Send template notification or email for user created
            try:
                _notify_user(user, 'Welcome', 'Welcome to the Tata Motors TNI System.')
            except Exception:
                pass
                
            messages.success(request, 'User created successfully.')
            return redirect('shop_user_assignment')
    else:
        form = UserCreateForm()
        
    return render(request, 'users/create.html', {
        'form': form,
        'page_title': 'Create User',
        'page_subtitle': 'Create new system user'
    })


def password_change_view(request):
    if request.method == 'POST':
        form = EnterprisePasswordChangeForm(request.user, request.POST)
        if form.is_valid():
            user = request.user
            user.set_password(form.cleaned_data['new_password'])
            user.save()
            profile = getattr(user, 'profile', None)
            if profile is not None:
                profile.must_change_password = False
                profile.password_changed_at = timezone.now()
                profile.save(update_fields=['must_change_password', 'password_changed_at'])

            from users.models import SecurityAlertLog
            SecurityAlertLog.objects.create(
                username=user.username,
                action=SecurityAlertLog.ACTION_PASSWORD_CHANGED,
                ip_address=request.META.get('REMOTE_ADDR'),
                user_agent=request.META.get('HTTP_USER_AGENT', ''),
                reason='Password changed'
            )
            update_session_auth_hash(request, user)
            _notify_user(request.user, 'Password Changed', 'Your password was changed successfully.', reverse('settings'))
            _log_audit(request.user, 'PASSWORD_CHANGED', 'Password changed successfully.', request=request)
            messages.success(request, 'Your password was changed successfully.')
            return redirect('settings')
    else:
        form = EnterprisePasswordChangeForm(request.user)
    return render(request, 'password_change.html', {'form': form})


@login_required(login_url='login')
def user_edit(request, pk):
    if not can_manage_users(request.user):
        messages.error(request, 'Permission denied.')
        return redirect('dashboard')
    user = get_object_or_404(User, pk=pk)
    profile = getattr(user, 'profile', None)
    if request.method == 'POST':
        form = UserEditForm(request.POST, instance=user)
        if form.is_valid():
            form.save()
            profile = getattr(user, 'profile', None)
            role = form.cleaned_data.get('role') or 'Employee'
            if profile is not None:
                profile.must_change_password = role == 'Shop Head'
                profile.save(update_fields=['must_change_password'])
            messages.success(request, 'User updated successfully.')
            return redirect('shop_user_assignment')
    else:
        initial = {}
        if profile:
            initial = {'role': profile.role, 'phone': profile.phone, 'location': profile.location}
        form = UserEditForm(instance=user, initial=initial)
    return render(request, 'users/edit.html', {'form': form, 'user_obj': user, 'profile': profile})


@login_required(login_url='login')
def user_delete(request, pk):
    if not can_manage_users(request.user):
        return render(request, '403.html', status=403)
    user = get_object_or_404(User, pk=pk)
    if request.method == 'POST':
        user.delete()
        messages.success(request, 'User deleted.')
        return redirect('shop_user_assignment')
    return render(request, 'users/confirm_delete.html', {'user_obj': user})


@login_required(login_url='login')
def user_toggle_active(request, pk):
    if not can_manage_users(request.user):
        return render(request, '403.html', status=403)
    user = get_object_or_404(User, pk=pk)
    was_active = user.is_active
    user.is_active = not user.is_active
    user.save()
    if user.is_active:
        _notify_user(user, 'Account Activated', 'Your account has been activated by the administrator.', reverse('user_dashboard'))
        try:
            _send_templated_email(user, 'Account Activated', {'shop': ''})
        except Exception:
            pass
        _log_audit(user, 'ACCOUNT_ACTIVATED', f"Activated account for '{user.username}'.", request=request)
    else:
        _notify_user(user, 'Account Deactivated', 'Your account has been deactivated by the administrator.', reverse('login'))
        try:
            _send_templated_email(user, 'Account Deactivated', {'shop': ''})
        except Exception:
            pass
        _log_audit(user, 'ACCOUNT_DEACTIVATED', f"Deactivated account for '{user.username}'.", request=request)
    messages.success(request, f'User {"activated" if user.is_active else "deactivated"}.')
    return redirect('shop_user_assignment')


@login_required(login_url='login')
def user_reset_password(request, pk):
    if not can_manage_users(request.user):
        return render(request, '403.html', status=403)
    user = get_object_or_404(User, pk=pk)
    if request.method == 'POST':
        form = UserResetPasswordForm(request.POST)
        if form.is_valid():
            temporary_password = (form.cleaned_data.get('password') or '').strip()
            if not temporary_password:
                temporary_password = ''.join(random.choices(string.ascii_letters + string.digits, k=12))
            user.set_password(temporary_password)
            SecurityAlertLog.objects.create(
                username=user.username,
                action=SecurityAlertLog.ACTION_PASSWORD_RESET,
                ip_address=request.META.get('REMOTE_ADDR'),
                user_agent=request.META.get('HTTP_USER_AGENT', ''),
                reason='Password reset by admin'
            )
            user.save()
            profile = getattr(user, 'profile', None)
            if profile is not None:
                profile.must_change_password = True
                profile.is_locked = False
                profile.failed_login_count = 0
                profile.save(update_fields=['must_change_password', 'is_locked', 'failed_login_count'])
            _notify_user(user, 'Password Reset Approved', 'A temporary password has been generated for you. Please change it on your next login.', reverse('password_change'))
            _log_audit(user, 'PASSWORD_RESET_APPROVED', f"Approved password reset for '{user.username}'.", request=request)
            messages.success(request, 'Password reset successfully.')
            return redirect('shop_user_assignment')
    else:
        form = UserResetPasswordForm()
    return render(request, 'users/reset_password.html', {'form': form, 'user_obj': user})


@login_required(login_url='login')
def user_toggle_lock(request, pk):
    if not can_manage_users(request.user):
        return render(request, '403.html', status=403)
    user = get_object_or_404(User, pk=pk)
    profile, _ = UserProfile.objects.get_or_create(user=user)
    profile.is_locked = not profile.is_locked
    if not profile.is_locked:
        profile.failed_login_count = 0
    profile.save(update_fields=['is_locked', 'failed_login_count'])
    SecurityAlertLog.objects.create(
        username=user.username,
        action=SecurityAlertLog.ACTION_ACCOUNT_LOCKED if profile.is_locked else SecurityAlertLog.ACTION_ACCOUNT_UNLOCKED,
        ip_address=request.META.get('REMOTE_ADDR'),
        user_agent=request.META.get('HTTP_USER_AGENT', ''),
        reason='Account locked' if profile.is_locked else 'Account unlocked'
    )
    messages.success(request, f'User account {"locked" if profile.is_locked else "unlocked"}.')
    return redirect('shop_user_assignment')


@login_required(login_url='login')
def email_center(request):
    if not can_manage_users(request.user):
        return render(request, '403.html', status=403)
    
    # Seed templates if they don't exist
    for choice in EmailTemplate.TEMPLATE_TYPES:
        EmailTemplate.get_template(choice[0])
        
    templates = EmailTemplate.objects.all().order_by('template_type')
    return render(request, 'email_center.html', {'templates': templates})


@login_required(login_url='login')
def email_template_edit(request, pk):
    if not can_manage_users(request.user):
        return render(request, '403.html', status=403)
    template_obj = get_object_or_404(EmailTemplate, pk=pk)
    if request.method == 'POST':
        form = EmailTemplateForm(request.POST, instance=template_obj)
        if form.is_valid():
            form.save()
            messages.success(request, f'Email template "{template_obj.template_type}" updated successfully.')
            return redirect('email_center')
    else:
        form = EmailTemplateForm(instance=template_obj)
    return render(request, 'email_template_form.html', {'form': form, 'template_obj': template_obj})


@login_required(login_url='login')
def email_bulk_send(request):
    if not can_manage_users(request.user):
        return render(request, '403.html', status=403)
    if request.method == 'POST':
        target_role = request.POST.get('target_role')
        subject = request.POST.get('subject')
        message = request.POST.get('message')
        
        # Get matching active users
        users = User.objects.filter(is_active=True)
        if target_role and target_role != 'All':
            users = users.filter(profile__role=target_role)
            
        recipients = [u.email for u in users if u.email]
        if recipients:
            try:
                send_mail(
                    subject=subject,
                    message=message,
                    from_email=None,
                    recipient_list=recipients,
                    fail_silently=False,
                )
                messages.success(request, f'Bulk email sent successfully to {len(recipients)} recipients.')
            except Exception as e:
                messages.error(request, f'Failed to send email: {e}')
        else:
            messages.warning(request, 'No active recipients with valid emails found for this role.')
            
    return redirect('email_center')


def forgot_password_view(request):
    """Show the admin-controlled password reset guidance for users."""
    request_type = request.GET.get('type', 'admin').lower()
    message = 'Please contact the HR Administrator to reset your password.'

    if request.method == 'POST':
        # The password reset flow is handled by HR administrators from the admin portal.
        return render(request, 'users/forgot_password.html', {'request_type': request_type, 'message': message})

    return render(request, 'users/forgot_password.html', {'request_type': request_type, 'message': message})
