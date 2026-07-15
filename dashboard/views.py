import csv
import json
import logging
from datetime import datetime, timedelta
from io import BytesIO

import pandas as pd
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db.models import Q, Count, F, Case, When, IntegerField, Prefetch
from django.http import JsonResponse, HttpResponse
from communications.services import send_platform_message
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter, A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch

from .services import (
    apply_upload,
    build_report_payload,
    export_dataframe_to_excel,
    export_dataframe_to_pdf,
    export_updated_upload_workbook,
    get_workbook_preview,
    get_report_data,
    get_report_filter_options,
    log_upload_change,
    normalize_report_filters,
    parse_upload,
    _resolve_employee,
    sync_workbook_changes,
    regenerate_all_reports,
)
from .analytics import build_dashboard_metrics, create_analytics_snapshot, get_financial_year_filter_options
from .models import (
    Shop, SubShop, Employee, TrainingProgram, EmployeeTraining,
    TrainingAssignment, Attendance, Report, UploadBatch, UploadedFile,
    Department, CostCenter, PSA, FIC, Notification, SystemAuditLog
)
from .forms import (
    ShopForm, SubShopForm, EmployeeForm, TrainingProgramForm,
    EmployeeTrainingForm, EmployeeTrainingFormSet, TrainingAssignmentForm, AttendanceForm,
    ReportForm, TNIUploadForm, AttendanceUploadForm, NotificationCreateForm
)
from django.core.exceptions import PermissionDenied

def sync_attendance_to_master_workbooks(attendance):
    employee = attendance.employee
    training = attendance.training
    status = attendance.attendance_status
    date_str = attendance.training_date.strftime('%Y-%m-%d') if attendance.training_date else ''
    
    uploaded_files = UploadedFile.objects.filter(
        batch__training_records__employee=employee
    ).distinct()
    
    for uf in uploaded_files:
        et_status = EmployeeTraining.objects.filter(employee=employee, training=training).first()
        old_status = et_status.status if et_status else 'Pending'
        
        log_upload_change(
            batch=uf.batch,
            uploaded_file=uf,
            employee=employee,
            sheet_name='Training Records',
            field_name=f"{training.name} Status",
            old_value=old_status,
            new_value=status,
            updated_by='system',
        )
        log_upload_change(
            batch=uf.batch,
            uploaded_file=uf,
            employee=employee,
            sheet_name='Training Records',
            field_name=f"{training.name} Actual",
            old_value='',
            new_value=date_str,
            updated_by='system',
        )
        sync_workbook_changes(uf.batch, uf)

def sync_attendance_to_training(attendance):
    EmployeeTraining.objects.update_or_create(
        employee=attendance.employee,
        training=attendance.training,
        defaults={
            'status': attendance.attendance_status,
            'completion_percentage': 100.0 if attendance.attendance_status == 'Completed' else 0.0,
            'completion_date': attendance.training_date,
            'upload_batch': attendance.upload_batch,
        }
    )

logger = logging.getLogger(__name__)


def _create_notification(
    *,
    sender=None,
    user=None,
    title='',
    message='',
    link='',
    notification_type=None,
    priority=None,
    expires_at=None,
    recipient_scope=None,
    recipients=None,
    psa=None,
    recipient_role='',
):
    if notification_type is None:
        notification_type = Notification.NotificationType.INFORMATION
    if priority is None:
        priority = Notification.Priority.MEDIUM
    if recipient_scope is None:
        if recipients:
            recipient_scope = 'selected'
        elif psa is not None:
            recipient_scope = 'psa'
        elif user is not None:
            recipient_scope = 'selected'
        else:
            recipient_scope = 'all'

    shared_kwargs = {
        'title': title,
        'message': message,
        'notification_type': notification_type,
        'priority': priority,
        'sender': sender,
        'link': link or '',
        'expires_at': expires_at,
        'recipient_scope': recipient_scope,
        'recipient_role': recipient_role or 'All Users',
    }

    if psa is not None:
        shared_kwargs['psa'] = psa

    if recipient_scope == 'all':
        return Notification.objects.create(user=None, **shared_kwargs)

    if recipient_scope == 'selected':
        target_users = []
        if recipients is not None:
            target_users = list(recipients)
        elif user is not None:
            target_users = [user]
        created = []
        for recipient in target_users:
            if recipient is None:
                continue
            recipient_kwargs = dict(shared_kwargs)
            recipient_kwargs['user'] = recipient
            recipient_kwargs['recipient_role'] = getattr(getattr(recipient, 'profile', None), 'role', 'User') or 'User'
            if getattr(getattr(recipient, 'profile', None), 'assigned_psa', None):
                recipient_kwargs['psa'] = getattr(recipient.profile, 'assigned_psa')
            created.append(Notification.objects.create(**recipient_kwargs))
        return created[0] if created else Notification.objects.create(user=None, **shared_kwargs)

    if recipient_scope == 'psa':
        target_users = []
        if psa is not None:
            target_users = list(User.objects.filter(is_active=True, profile__assigned_psa=psa).distinct())
        created = []
        for recipient in target_users:
            recipient_kwargs = dict(shared_kwargs)
            recipient_kwargs['user'] = recipient
            recipient_kwargs['recipient_role'] = getattr(getattr(recipient, 'profile', None), 'role', 'User') or 'User'
            recipient_kwargs['psa'] = psa
            created.append(Notification.objects.create(**recipient_kwargs))
        return created[0] if created else Notification.objects.create(user=None, **shared_kwargs)

    return Notification.objects.create(user=user, **shared_kwargs)


def is_admin_or_hr(user):
    try:
        return user.is_superuser or (hasattr(user, 'profile') and user.profile.role in ('Admin', 'HR', 'HR Admin'))
    except Exception:
        return False


def is_shop_head(user):
    try:
        if not hasattr(user, 'profile'):
            return False
        return user.profile.role in ('Shop Head', 'Manager') or (user.profile.role == 'User' and user.profile.assigned_shops.exists())
    except Exception:
        return False


def _normalize_upload_year_filter_value(raw_value):
    value = (raw_value or '').strip()
    if not value:
        return None
    if value.isdigit():
        return int(value)
    if '-' in value:
        parts = value.split('-', 1)
        if len(parts) == 2 and parts[0].isdigit():
            return int(parts[0]) + 1
    return None


def get_filtered_employees(request, allowed_shops=None):
    qs = Employee.objects.select_related('shop', 'psa', 'department').prefetch_related('training_records', 'attendance_records')

    if allowed_shops is not None:
        if hasattr(allowed_shops, 'exists'):
            if allowed_shops.exists():
                if not is_admin_or_hr(request.user):
                    qs = qs.filter(shop__in=allowed_shops)
            else:
                qs = qs.filter(shop__in=Shop.objects.none())

    query = (request.GET.get('q') or '').strip()
    if query:
        qs = qs.filter(
            Q(name__icontains=query) |
            Q(employee_id__icontains=query) |
            Q(t_number__icontains=query) |
            Q(email__icontains=query)
        )

    employee_id = (request.GET.get('employee') or '').strip()
    if employee_id:
        qs = qs.filter(pk=employee_id)

    psa_id = (request.GET.get('psa') or '').strip()
    if psa_id:
        qs = qs.filter(psa_id=psa_id)

    grade = (request.GET.get('grade') or '').strip()
    if grade:
        qs = qs.filter(grade_band=grade)

    training_status = (request.GET.get('training_status') or '').strip()
    if training_status:
        if training_status in ('Completed Trainings', 'Completed'):
            qs = qs.filter(training_records__status='Completed')
        elif training_status in ('Pending Trainings', 'Pending'):
            qs = qs.filter(training_records__status__in=['Pending', 'Overdue'])
        elif training_status == 'Not Assigned':
            qs = qs.filter(training_records__isnull=True)
        elif training_status == 'Assigned Trainings':
            qs = qs.filter(training_records__isnull=False)
            
    from_year = (request.GET.get('from_year') or '').strip()
    if from_year:
        try:
            start_year = int(from_year)
            start_date = date(start_year, 4, 1)
            qs = qs.filter(
                Q(training_records__completion_date__gte=start_date) | 
                Q(training_records__due_date__gte=start_date)
            )
        except ValueError:
            pass

    to_year = (request.GET.get('to_year') or '').strip()
    if to_year:
        try:
            end_year = int(to_year) + 1
            end_date = date(end_year, 3, 31)
            qs = qs.filter(
                Q(training_records__completion_date__lte=end_date) | 
                Q(training_records__due_date__lte=end_date)
            )
        except ValueError:
            pass

    attendance_status = (request.GET.get('attendance_status') or '').strip()
    if attendance_status:
        if attendance_status == 'Completed':
            qs = qs.filter(attendance_records__attendance_status='Completed')
        elif attendance_status == 'Pending':
            qs = qs.filter(attendance_records__attendance_status='Pending')
        elif attendance_status == 'No Records':
            qs = qs.filter(attendance_records__isnull=True)

    upload_batch = (request.GET.get('upload_batch') or '').strip()
    if upload_batch:
        qs = qs.filter(
            Q(training_records__upload_batch_id=upload_batch) |
            Q(attendance_records__upload_batch_id=upload_batch)
        )

    upload_year_value = _normalize_upload_year_filter_value(request.GET.get('upload_year'))
    if upload_year_value is not None:
        qs = qs.filter(
            Q(training_records__upload_batch__upload_year=upload_year_value) |
            Q(attendance_records__upload_batch__upload_year=upload_year_value)
        )

    from_year_str = (request.GET.get('from_year') or '').strip()
    if from_year_str and from_year_str.isdigit():
        from_year_int = int(from_year_str)
        from_date = date(from_year_int, 4, 1)
        qs = qs.filter(
            Q(training_records__due_date__gte=from_date) | 
            Q(training_records__completion_date__gte=from_date) | 
            Q(training_records__upload_batch__upload_year__gte=from_year_int)
        )
        
    to_year_str = (request.GET.get('to_year') or '').strip()
    if to_year_str and to_year_str.isdigit():
        to_year_int = int(to_year_str)
        to_date = date(to_year_int + 1, 3, 31)
        qs = qs.filter(
            Q(training_records__due_date__lte=to_date) | 
            Q(training_records__completion_date__lte=to_date) | 
            Q(training_records__upload_batch__upload_year__lte=to_year_int)
        )

    return qs.distinct().order_by('name')


def get_user_shops(user):
    if is_admin_or_hr(user):
        return Shop.objects.all()
    elif is_shop_head(user):
        return user.profile.assigned_shops.all()
    return Shop.objects.none()


def get_user_upload_batches(user):
    if is_admin_or_hr(user):
        return UploadBatch.objects.all()

    if is_shop_head(user):
        allowed_shops = get_user_shops(user)
        assigned_psa = getattr(user.profile, 'assigned_psa', None)
        qs = UploadBatch.objects.filter(
            Q(training_records__employee__shop__in=allowed_shops) |
            Q(attendance_records__employee__shop__in=allowed_shops)
        ).distinct()
        if assigned_psa:
            qs = qs.filter(
                Q(training_records__employee__psa=assigned_psa) |
                Q(attendance_records__employee__psa=assigned_psa)
            ).distinct()
        return qs

    return UploadBatch.objects.none()


def normalize_attendance_status(value):
    if value is None:
        return 'Pending'
    if isinstance(value, str):
        value = value.strip().lower()
        if value in {'present', 'completed', 'yes', '1', 'true'}:
            return 'Completed'
        if value in {'absent', 'pending', 'no', '0', 'false'}:
            return 'Pending'
    return str(value)


@login_required(login_url='login')
def user_dashboard(request):
    if is_shop_head(request.user) and not is_admin_or_hr(request.user):
        return redirect('shophead_dashboard')
        
    allowed_shops = get_user_shops(request.user)
    employee = getattr(request.user, 'employee_profile', None)
    has_shops = allowed_shops.exists()
    # By default, if the user has shop-level access (shop head / admin), keep existing behaviour
    if has_shops:
        total_employees = Employee.objects.filter(shop__in=allowed_shops).distinct().count()
        total_psas = PSA.objects.filter(employee__shop__in=allowed_shops).distinct().count()
        total_training_programs = TrainingProgram.objects.filter(employeetraining__employee__shop__in=allowed_shops).distinct().count()
        total_trainings = EmployeeTraining.objects.filter(employee__shop__in=allowed_shops).count()
        completed_trainings = EmployeeTraining.objects.filter(employee__shop__in=allowed_shops, status='Completed').count()
        pending_trainings = EmployeeTraining.objects.filter(employee__shop__in=allowed_shops, status__in=['Pending', 'Overdue']).count()
        not_assigned_trainings = EmployeeTraining.objects.filter(employee__shop__in=allowed_shops).filter(Q(status__in=['Not Assigned', '']) | Q(status__isnull=True)).count()
    else:
        # For regular users, use their own completed upload batches (files they uploaded) as the data source
        user_batches = UploadBatch.objects.filter(created_by=request.user, status=UploadBatch.STATUS_COMPLETED)
        # Also include batches the user may be explicitly authorized to view via assigned_shops
        assigned_shops = getattr(getattr(request.user, 'profile', None), 'assigned_shops', None)
        if assigned_shops and assigned_shops.exists():
            shop_batches = UploadBatch.objects.filter(
                Q(training_records__employee__shop__in=assigned_shops) |
                Q(attendance_records__employee__shop__in=assigned_shops)
            ).distinct()
            user_batches = (user_batches | shop_batches).distinct()

        if user_batches.exists():
            records = EmployeeTraining.objects.filter(upload_batch__in=user_batches)
            total_employees = Employee.objects.filter(training_records__upload_batch__in=user_batches).distinct().count()
            total_psas = PSA.objects.filter(employee__training_records__upload_batch__in=user_batches).distinct().count()
            total_training_programs = TrainingProgram.objects.filter(employee_trainings__upload_batch__in=user_batches).distinct().count()
            total_trainings = records.count()
            completed_trainings = records.filter(status='Completed').count()
            pending_trainings = records.filter(status__in=['Pending', 'Overdue']).count()
            not_assigned_trainings = records.filter(Q(status__in=['Not Assigned', '']) | Q(status__isnull=True)).count()
        else:
            total_employees = total_psas = total_training_programs = total_trainings = 0
            completed_trainings = pending_trainings = not_assigned_trainings = 0

    status_pie_labels = json.dumps(['Completed', 'Pending', 'Not Assigned'])
    status_pie_values = json.dumps([completed_trainings, pending_trainings, not_assigned_trainings])

    # Determine assigned PSA display name for the user (if any)
    profile = getattr(request.user, 'profile', None)
    assigned_psa_name = None
    if profile is not None and getattr(profile, 'assigned_psa', None) is not None:
        assigned_psa_name = getattr(profile.assigned_psa, 'name', None)

    context = {
        'page_title': 'My Dashboard',
        'page_subtitle': 'User Portal',
        'employee': employee,
        'user_role': getattr(getattr(request.user, 'profile', None), 'role', getattr(request.user, 'is_staff', False) and 'Admin' or 'User'),
        'assigned_psa_name': assigned_psa_name,
        'allowed_shops': allowed_shops,
        'total_employees': total_employees,
        'total_psa': total_psas,
        'total_psas': total_psas,
        'total_training_programs': total_training_programs,
        'total_training_assignments': total_training_programs,
        'total_trainings': total_trainings,
        'completed_trainings': completed_trainings,
        'pending_trainings': pending_trainings,
        'not_assigned_trainings': not_assigned_trainings,
        'status_pie_labels': status_pie_labels,
        'status_pie_values': status_pie_values,
    }
    return render(request, 'user_dashboard.html', context)


@login_required(login_url='login')
def user_employee_list(request):
    if is_shop_head(request.user) and not is_admin_or_hr(request.user):
        from . import shophead_views
        return shophead_views.shophead_employee_list(request)
    
    allowed_shops = get_user_shops(request.user)
    employees = get_filtered_employees(request, allowed_shops)
    
    paginator = Paginator(employees, 50)
    page = request.GET.get('page', 1)
    page_obj = paginator.get_page(page)
    custom_page_range = paginator.get_elided_page_range(page_obj.number, on_each_side=2, on_ends=1)
    
    context = {
        'page_title': 'Employees',
        'page_subtitle': 'View Company Employees',
        'page_obj': page_obj,
        'custom_page_range': custom_page_range,
        'employees': page_obj.object_list,
        'query': request.GET.get('q', '').strip(),
    }
    return render(request, 'employee_list.html', context)


@login_required(login_url='login')
def user_report_list(request):
    if is_shop_head(request.user) and not is_admin_or_hr(request.user):
        from . import shophead_views
        return shophead_views.shophead_report_list(request)
    
    allowed_shops = get_user_shops(request.user)
    reports = Report.objects.filter(generated_by=request.user).select_related('generated_by')
    
    paginator = Paginator(reports, 25)
    page = request.GET.get('page', 1)
    page_obj = paginator.get_page(page)

    filter_options = get_report_filter_options(allowed_shops=allowed_shops)
    has_uploaded_data = bool(
        UploadBatch.objects.filter(
            approval_status='Approved',
            status=UploadBatch.STATUS_COMPLETED,
            upload_type__in=['TNI', 'Attendance'],
        ).exists()
    )
    
    context = {
        'page_title': 'Reports',
        'page_subtitle': 'View Generated Reports',
        'page_obj': page_obj,
        'reports': page_obj.object_list,
        'has_uploaded_data': has_uploaded_data,
        'batches': filter_options['batches'],
        'upload_years': filter_options['upload_years'],
        'trainings': filter_options['trainings'],
        'psas': filter_options['psas'],
        'grades': filter_options['grades'],
        'employees': filter_options['employees'],
        'status_choices': filter_options['status_choices'],
        'report_type_choices': Report.REPORT_TYPE_CHOICES,
        'selected_report_type': request.GET.get('report_type', ''),
        'selected_batch': request.GET.get('batch', ''),
        'selected_upload_year': request.GET.get('upload_year', ''),
        'selected_training': request.GET.get('training', ''),
        'selected_psa': request.GET.get('psa', ''),
        'selected_grade': request.GET.get('grade', ''),
        'selected_employee': request.GET.get('employee', ''),
        'selected_status': request.GET.get('status', ''),
        'selected_shop': request.GET.get('shop', ''),
    }
    return render(request, 'report_list.html', context)


@login_required(login_url='login')
def user_attendance_list(request):
    if is_shop_head(request.user) and not is_admin_or_hr(request.user):
        from . import shophead_views
        return shophead_views.shophead_attendance_list(request)
    
    allowed_shops = get_user_shops(request.user)
    
    # For regular users, show attendance from their assigned shops or their own uploads
    if allowed_shops.exists():
        attendance_qs = Attendance.objects.filter(
            employee__shop__in=allowed_shops,
            upload_batch__isnull=False
        ).select_related('employee', 'training', 'upload_batch').order_by('-training_date')
    else:
        # If no shops assigned, show empty list
        attendance_qs = Attendance.objects.none()
    
    search_query = request.GET.get('q', '').strip()
    if search_query:
        attendance_qs = attendance_qs.filter(
            Q(employee__name__icontains=search_query) |
            Q(employee__t_number__icontains=search_query) |
            Q(training__name__icontains=search_query)
        )
    
    completed_count = attendance_qs.filter(attendance_status='Completed').count()
    pending_count = attendance_qs.filter(attendance_status='Pending').count()
    
    paginator = Paginator(attendance_qs, 25)
    page = request.GET.get('page', 1)
    page_obj = paginator.get_page(page)
    
    context = {
        'page_title': 'Attendance Records',
        'page_subtitle': 'View attendance data for your organization',
        'attendance': page_obj.object_list,
        'page_obj': page_obj,
        'completed_count': completed_count,
        'pending_count': pending_count,
        'query': search_query,
    }
    return render(request, 'user_attendance_list.html', context)


@login_required(login_url='login')
def user_tni_upload(request):
    from . import shophead_views

    if is_shop_head(request.user) and not is_admin_or_hr(request.user):
        return shophead_views.shophead_tni_upload(request)

    from .forms import TNIUploadForm

    if request.method == 'POST':
        form = TNIUploadForm(request.POST, request.FILES)
        if form.is_valid():
            uploaded_file = form.cleaned_data['file']
            original_name = form.cleaned_data['original_name']
            upload_year = form.cleaned_data['upload_year']

            batch = UploadBatch.objects.create(
                title=original_name,
                created_by=request.user,
                upload_year=upload_year,
                status=UploadBatch.STATUS_PENDING,
                approval_status='Pending',
                upload_type='TNI',
                total_records=0,
            )

            UploadedFile.objects.create(
                batch=batch,
                original_name=uploaded_file.name,
                file=uploaded_file,
                uploaded_by=request.user,
            )

            _create_notification(
                sender=request.user,
                user=request.user,
                title='TNI Upload Submitted',
                message=f"Your TNI upload '{batch.title}' is pending approval.",
                link=reverse('user_tni_upload'),
                notification_type=Notification.NotificationType.TRAINING,
                priority=Notification.Priority.MEDIUM,
            )
            _create_notification(
                sender=request.user,
                user=None,
                title='New TNI Upload Pending Approval',
                message=f"A new TNI upload batch '{batch.title}' by {request.user.get_full_name() or request.user.username} is pending approval.",
                link=reverse('upload_history'),
                notification_type=Notification.NotificationType.TRAINING,
                priority=Notification.Priority.MEDIUM,
            )

            messages.success(request, 'TNI file uploaded successfully. It is now pending approval by the HR Admin.')
            return redirect('user_tni_upload')
    else:
        form = TNIUploadForm()

    batches = UploadBatch.objects.filter(created_by=request.user, upload_type='TNI').order_by('-created_at')
    return render(request, 'user_tni_upload.html', {'form': form, 'batches': batches})


@login_required(login_url='login')
def user_attendance_upload(request):
    from . import shophead_views

    if is_shop_head(request.user) and not is_admin_or_hr(request.user):
        return shophead_views.shophead_attendance_upload(request)

    from .forms import AttendanceUploadForm

    if request.method == 'POST':
        form = AttendanceUploadForm(request.POST, request.FILES)
        if form.is_valid():
            uploaded_file = form.cleaned_data['file']
            batch_name = form.cleaned_data['batch_name']
            upload_year = int(form.cleaned_data['upload_year'])

            allowed_shops = get_user_shops(request.user)
            try:
                if uploaded_file.name.lower().endswith('.csv'):
                    df = pd.read_csv(uploaded_file)
                else:
                    df = pd.read_excel(uploaded_file)
                df = df.fillna('')

                def normalize_header(header):
                    if header is None:
                        return ''
                    return str(header).strip().lower().replace('-', '_').replace(' ', '_')

                headers = {normalize_header(col): col for col in df.columns}

                def lookup(column):
                    return headers.get(normalize_header(column))

                required_columns = ['t_no', 'employee_name', 'psa', 'grade', 'training_name', 'training_date', 'attendance_status', 'duration_hours', 'trainer_name']
                missing = [col for col in required_columns if lookup(col) is None]
                if missing:
                    raise ValueError(f'Missing columns: {", ".join(missing)}.')

                t_nos = [str(row.get(lookup('t_no') or '', '')).strip() for _, row in df.iterrows() if str(row.get(lookup('t_no') or '', '')).strip()]
                employees_in_db = {emp.t_number: emp for emp in Employee.objects.filter(t_number__in=t_nos)}

                validation_errors = []
                for index, row in df.iterrows():
                    row_num = index + 2
                    t_no = str(row.get(lookup('t_no') or '', '')).strip()
                    if not t_no:
                        validation_errors.append(f"Row {row_num}: missing T_No.")
                        continue

                    emp = employees_in_db.get(t_no)
                    if not emp:
                        validation_errors.append(f"Row {row_num}: Employee with T Number '{t_no}' not found in database.")
                        continue

                    shop_name = emp.shop.name if getattr(emp, 'shop', None) else 'Unassigned'
                    if not allowed_shops.filter(pk=emp.shop_id).exists():
                        validation_errors.append(
                            f"Row {row_num}: Employee with T Number '{t_no}' belongs to Shop '{shop_name}', which is not assigned to you."
                        )

                if validation_errors:
                    for err in validation_errors[:10]:
                        messages.error(request, err)
                    return render(request, 'user_attendance_upload.html', {'form': form, 'batches': UploadBatch.objects.filter(created_by=request.user, upload_type='Attendance').order_by('-created_at')})

                batch = UploadBatch.objects.create(
                    title=batch_name,
                    created_by=request.user,
                    upload_year=upload_year,
                    status=UploadBatch.STATUS_PENDING,
                    approval_status='Pending',
                    upload_type='Attendance',
                    total_records=0,
                )

                UploadedFile.objects.create(
                    batch=batch,
                    original_name=uploaded_file.name,
                    file=uploaded_file,
                    uploaded_by=request.user,
                )

                _create_notification(
                    sender=request.user,
                    user=request.user,
                    title='Attendance Upload Submitted',
                    message=f"Your attendance upload '{batch.title}' is pending approval.",
                    link=reverse('user_attendance_upload'),
                    notification_type=Notification.NotificationType.INFORMATION,
                    priority=Notification.Priority.MEDIUM,
                )
                _create_notification(
                    sender=request.user,
                    user=None,
                    title='New Attendance Upload Pending Approval',
                    message=f"A new attendance upload batch '{batch.title}' by {request.user.get_full_name() or request.user.username} is pending approval.",
                    link=reverse('upload_history'),
                    notification_type=Notification.NotificationType.INFORMATION,
                    priority=Notification.Priority.MEDIUM,
                )

                messages.success(request, 'Attendance file uploaded successfully. It is now pending approval by the HR Admin.')
                return redirect('user_attendance_upload')
            except Exception as exc:
                messages.error(request, str(exc))
                return render(request, 'user_attendance_upload.html', {'form': form, 'batches': UploadBatch.objects.filter(created_by=request.user, upload_type='Attendance').order_by('-created_at')})
    else:
        form = AttendanceUploadForm()

    batches = UploadBatch.objects.filter(created_by=request.user, upload_type='Attendance').order_by('-created_at')
    return render(request, 'user_attendance_upload.html', {'form': form, 'batches': batches})


def _placeholder_view(request, template_name, page_title, page_subtitle=None):
    context = {
        'page_title': page_title,
        'page_subtitle': page_subtitle or page_title,
    }
    return render(request, template_name, context)


@login_required(login_url='login')
def subshop_list(request):
    return _placeholder_view(request, 'subshop_list.html', 'Subshops', 'Manage subshops')


@login_required(login_url='login')
def subshop_detail(request, pk):
    return _placeholder_view(request, 'subshop_detail.html', 'Subshop Details', 'View subshop details')


@login_required(login_url='login')
def subshop_create(request):
    return _placeholder_view(request, 'subshop_form.html', 'Create Subshop', 'Add a new subshop')


@login_required(login_url='login')
def subshop_edit(request, pk):
    return _placeholder_view(request, 'subshop_form.html', 'Edit Subshop', 'Update subshop information')


@login_required(login_url='login')
def subshop_delete(request, pk):
    return _placeholder_view(request, 'subshop_confirm_delete.html', 'Delete Subshop', 'Confirm deletion')


@login_required(login_url='login')
@login_required(login_url='login')
def employee_list(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to view employees.")
        
    allowed_shops = get_user_shops(request.user)
    employees_qs = get_filtered_employees(request, allowed_shops)
    
    paginator = Paginator(employees_qs, 25)
    page = request.GET.get('page', 1)
    page_obj = paginator.get_page(page)
    
    psas = PSA.objects.filter(employee__training_records__isnull=False).distinct()
    if not psas.exists():
        psas = PSA.objects.all()
        
    grades = list(
        Employee.objects.exclude(grade_band__isnull=True)
        .exclude(grade_band='')
        .values_list('grade_band', flat=True)
        .distinct()
        .order_by('grade_band')
    )
    
    upload_batches = UploadBatch.objects.all().order_by('-created_at')
    upload_years = [
        f"{year - 1}-{str(year)[-2:]}"
        for year in range(2021, 2042)
    ]

    employee_choices_qs = Employee.objects.all().order_by('name')
    employee_choices = employee_choices_qs.values('pk', 'employee_id', 'name')
    
    context = {
        'page_title': 'Employees',
        'page_subtitle': 'Manage employee records',
        'employees': page_obj.object_list,
        'page_obj': page_obj,
        'psas': psas,
        'grades': grades,
        'upload_batches': upload_batches,
        'upload_years': upload_years,
        'selected_psa': request.GET.get('psa', ''),
        'selected_grade': request.GET.get('grade', ''),
        'selected_training_status': request.GET.get('training_status', ''),
        'selected_attendance_status': request.GET.get('attendance_status', ''),
        'selected_employee': request.GET.get('employee', ''),
        'selected_upload_batch': request.GET.get('upload_batch', ''),
        'selected_upload_year': request.GET.get('upload_year', ''),
        'employee_choices': employee_choices,
        'query': request.GET.get('q', ''),
        'query_params': request.GET.urlencode(),
    }
    return render(request, 'employee_list.html', context)


@login_required(login_url='login')
def employee_detail(request, pk):
    employee = get_object_or_404(Employee, pk=pk)
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to view this employee.")
    
    trainings = EmployeeTraining.objects.filter(employee=employee).select_related('training', 'upload_batch')
    attendance = Attendance.objects.filter(employee=employee).select_related('training', 'upload_batch')
    
    context = {
        'page_title': employee.name,
        'page_subtitle': f"Employee ID: {employee.employee_id or '-'}",
        'employee': employee,
        'trainings': trainings,
        'attendance': attendance,
    }
    return render(request, 'employee_detail.html', context)


@login_required(login_url='login')
def employee_create(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to create employees.")
        
    if request.method == 'POST':
        form = EmployeeForm(request.POST)
        if form.is_valid():
            employee = form.save()
            formset = EmployeeTrainingFormSet(request.POST, instance=employee)
            if formset.is_valid():
                formset.save()
            messages.success(request, f"Employee '{employee.name}' created successfully.")
            return redirect('employee_list')
    else:
        form = EmployeeForm()
        formset = EmployeeTrainingFormSet()
        
    context = {
        'page_title': 'Create Employee',
        'page_subtitle': 'Add a new employee record',
        'form': form,
        'formset': formset,
    }
    return render(request, 'employee_form.html', context)


@login_required(login_url='login')
def employee_edit(request, pk):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to edit employees.")
        
    employee = get_object_or_404(Employee, pk=pk)
    if request.method == 'POST':
        form = EmployeeForm(request.POST, instance=employee)
        formset = EmployeeTrainingFormSet(request.POST, instance=employee)
        if form.is_valid() and formset.is_valid():
            original_employee = Employee.objects.get(pk=employee.pk)
            old_name = original_employee.name
            old_t_number = original_employee.t_number
            
            form.save()
            
            # Log changes for employee name and t number in master workbook
            for et in employee.training_records.all():
                if et.upload_batch:
                    uploaded_file = UploadedFile.objects.filter(batch=et.upload_batch).first()
                    if uploaded_file:
                        if old_name != employee.name:
                            log_upload_change(
                                batch=et.upload_batch,
                                uploaded_file=uploaded_file,
                                employee=employee,
                                sheet_name='Training Records',
                                field_name='Complete name',
                                old_value=old_name,
                                new_value=employee.name,
                                updated_by=request.user.username,
                            )
                        if old_t_number != employee.t_number:
                            log_upload_change(
                                batch=et.upload_batch,
                                uploaded_file=uploaded_file,
                                employee=employee,
                                sheet_name='Training Records',
                                field_name='T. No',
                                old_value=old_t_number,
                                new_value=employee.t_number,
                                updated_by=request.user.username,
                            )
            
            # Save and log changes for training records
            for f in formset.forms:
                if f.instance.pk:
                    try:
                        old_status = EmployeeTraining.objects.get(pk=f.instance.pk).status
                        old_actual = EmployeeTraining.objects.get(pk=f.instance.pk).actual
                    except EmployeeTraining.DoesNotExist:
                        old_status, old_actual = '', ''
                else:
                    old_status, old_actual = '', ''
                    
                et_instance = f.save(commit=False)
                if not f.cleaned_data.get('DELETE', False):
                    new_status = f.cleaned_data.get('status')
                    new_actual = f.cleaned_data.get('actual')
                    
                    batch = et_instance.upload_batch or employee.training_records.all().first().upload_batch if employee.training_records.exists() else None
                    if batch:
                        uploaded_file = UploadedFile.objects.filter(batch=batch).first()
                        if uploaded_file:
                            if old_status != new_status:
                                log_upload_change(
                                    batch=batch,
                                    uploaded_file=uploaded_file,
                                    employee=employee,
                                    sheet_name='Training Records',
                                    field_name=f"{et_instance.training.name} Status",
                                    old_value=old_status,
                                    new_value=new_status,
                                    updated_by=request.user.username,
                                )
                            if old_actual != new_actual:
                                log_upload_change(
                                    batch=batch,
                                    uploaded_file=uploaded_file,
                                    employee=employee,
                                    sheet_name='Training Records',
                                    field_name=f"{et_instance.training.name} Actual",
                                    old_value=old_actual,
                                    new_value=new_actual,
                                    updated_by=request.user.username,
                                )
                                
            formset.save()
            
            # Sync workbook changes to the disk file
            for et in employee.training_records.all():
                if et.upload_batch:
                    uploaded_file = UploadedFile.objects.filter(batch=et.upload_batch).first()
                    if uploaded_file:
                        sync_workbook_changes(et.upload_batch, uploaded_file)
                        
            messages.success(request, f"Employee '{employee.name}' updated successfully.")
            return redirect('employee_list')
    else:
        form = EmployeeForm(instance=employee)
        formset = EmployeeTrainingFormSet(instance=employee)
        
    context = {
        'page_title': 'Edit Employee',
        'page_subtitle': employee.name,
        'form': form,
        'formset': formset,
        'employee': employee,
    }
    return render(request, 'employee_form.html', context)


@login_required(login_url='login')
def employee_delete(request, pk):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to delete employees.")
        
    employee = get_object_or_404(Employee, pk=pk)
    if request.method == 'POST':
        employee.delete()
        messages.success(request, f"Employee '{employee.name}' deleted successfully.")
        return redirect('employee_list')
        
    context = {
        'page_title': 'Delete Employee',
        'page_subtitle': employee.name,
        'employee': employee,
    }
    return render(request, 'employee_confirm_delete.html', context)


@login_required(login_url='login')
def training_list(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to view training programs.")
        
    trainings_qs = TrainingProgram.objects.all().order_by('name')
    
    query = (request.GET.get('q') or '').strip()
    if query:
        trainings_qs = trainings_qs.filter(name__icontains=query)
        
    paginator = Paginator(trainings_qs, 25)
    page = request.GET.get('page', 1)
    page_obj = paginator.get_page(page)
    
    # By default only list employees (one row per employee). Only prefetch training records when a search is active
    if query:
        assignments_qs = Employee.objects.filter(training_records__isnull=False).distinct().select_related('psa').prefetch_related(
            Prefetch(
                'training_records',
                queryset=EmployeeTraining.objects.select_related('training').order_by('training__name')
            )
        ).filter(
            Q(name__icontains=query) |
            Q(t_number__icontains=query) |
            Q(training_records__training__name__icontains=query)
        ).distinct().order_by('name')
        show_trainings = True
    else:
        assignments_qs = Employee.objects.filter(training_records__isnull=False).distinct().select_related('psa').order_by('name')
        show_trainings = False
        
    assignments_paginator = Paginator(assignments_qs, 25)
    assignment_page = request.GET.get('assignment_page', 1)
    assignments_page_obj = assignments_paginator.get_page(assignment_page)
    # Prepare an elided page range for the assignments paginator to avoid rendering huge page lists
    try:
        assignments_page_range = assignments_page_obj.paginator.get_elided_page_range(assignments_page_obj.number, on_each_side=2, on_ends=1)
    except Exception:
        assignments_page_range = list(assignments_page_obj.paginator.page_range)
    context = {
        'page_title': 'Training Programs',
        'page_subtitle': 'Manage system training programs',
        'trainings': page_obj.object_list,
        'page_obj': page_obj,
        'query': query,
        'assignment_employees': assignments_page_obj.object_list,
        'assignments_page_obj': assignments_page_obj,
        'show_trainings': show_trainings,
        'assignments_page_range': assignments_page_range,
    }
    return render(request, 'training_list.html', context)


@login_required(login_url='login')
def training_create(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to create training programs.")
        
    if request.method == 'POST':
        form = TrainingProgramForm(request.POST)
        if form.is_valid():
            training = form.save()
            messages.success(request, f"Training program '{training.name}' created successfully.")
            return redirect('training_list')
    else:
        form = TrainingProgramForm()
        
    context = {
        'page_title': 'Create Training Program',
        'page_subtitle': 'Add a new training program',
        'form': form,
    }
    return render(request, 'training_form.html', context)


@login_required(login_url='login')
def training_edit(request, pk):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to edit training programs.")
        
    training = get_object_or_404(TrainingProgram, pk=pk)
    if request.method == 'POST':
        form = TrainingProgramForm(request.POST, instance=training)
        if form.is_valid():
            form.save()
            messages.success(request, f"Training program '{training.name}' updated successfully.")
            return redirect('training_list')
    else:
        form = TrainingProgramForm(instance=training)
        
    context = {
        'page_title': 'Edit Training Program',
        'page_subtitle': training.name,
        'form': form,
        'training': training,
    }
    return render(request, 'training_form.html', context)


@login_required(login_url='login')
def training_delete(request, pk):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to delete training programs.")
        
    training = get_object_or_404(TrainingProgram, pk=pk)
    if request.method == 'POST':
        training.delete()
        messages.success(request, f"Training program '{training.name}' deleted successfully.")
        return redirect('training_list')
        
    context = {
        'page_title': 'Delete Training Program',
        'page_subtitle': training.name,
        'training': training,
    }
    return render(request, 'training_confirm_delete.html', context)


@login_required(login_url='login')
def training_detail(request, pk):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to view training program details.")
        
    training = get_object_or_404(TrainingProgram, pk=pk)
    records = EmployeeTraining.objects.filter(training=training).select_related('employee')
    
    context = {
        'page_title': training.name,
        'page_subtitle': 'Training Program Details',
        'training': training,
        'records': records,
    }
    return render(request, 'training_detail.html', context)


@login_required(login_url='login')
def training_toggle_active(request, pk):
    return redirect('training_list')


@login_required(login_url='login')
def export_training_report(request, pk):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to export training reports.")
        
    training = get_object_or_404(TrainingProgram, pk=pk)
    records = EmployeeTraining.objects.filter(training=training).select_related('employee', 'employee__shop')
    
    data = []
    for r in records:
        data.append({
            'Employee ID': r.employee.employee_id or '',
            'T Number': r.employee.t_number or '',
            'Employee Name': r.employee.name or '',
            'Shop': r.employee.shop.name if r.employee.shop else '',
            'Training Status': r.status or '',
            'Completion Date': r.completion_date or '',
            'Completion %': r.completion_percentage or 0.0,
        })
        
    df = pd.DataFrame(data)
    if df.empty:
        df = pd.DataFrame(columns=['Employee ID', 'T Number', 'Employee Name', 'Shop', 'Training Status', 'Completion Date', 'Completion %'])
        
    fmt = request.GET.get('format', 'csv').lower()
    if fmt == 'pdf':
        buffer = export_dataframe_to_pdf(df, title=f"Training Report - {training.name}")
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="training_{training.pk}_report.pdf"'
        return response
    elif fmt in ('xlsx', 'excel'):
        buffer = export_dataframe_to_excel(df)
        response = HttpResponse(buffer.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="training_{training.pk}_report.xlsx"'
        return response
    else:
        response = HttpResponse(df.to_csv(index=False), content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="training_{training.pk}_report.csv"'
        return response


@login_required(login_url='login')
def export_employees_report(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to export employees.")
        
    allowed_shops = get_user_shops(request.user)
    employees_qs = get_filtered_employees(request, allowed_shops)
    
    data = []
    for emp in employees_qs:
        data.append({
            'Employee ID': emp.employee_id or '',
            'T Number': emp.t_number or '',
            'Name': emp.name or '',
            'Shop': emp.shop.name if emp.shop else '',
            'SubShop': emp.subshop.name if emp.subshop else '',
            'PSA': emp.psa.name if emp.psa else '',
            'Grade': emp.grade_band or '',
            'Department': emp.department.name if emp.department else '',
            'Status': 'Active' if emp.is_active else 'Inactive',
        })
        
    df = pd.DataFrame(data)
    if df.empty:
        df = pd.DataFrame(columns=['Employee ID', 'T Number', 'Name', 'Shop', 'SubShop', 'PSA', 'Grade', 'Department', 'Status'])
        
    fmt = request.GET.get('format', 'csv').lower()
    if fmt == 'pdf':
        buffer = export_dataframe_to_pdf(df, title='Employee Report')
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = 'attachment; filename="employees_report.pdf"'
        return response
    elif fmt in ('xlsx', 'excel'):
        buffer = export_dataframe_to_excel(df)
        response = HttpResponse(buffer.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = 'attachment; filename="employees_report.xlsx"'
        return response
    else:
        response = HttpResponse(df.to_csv(index=False), content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="employees_report.csv"'
        return response


@login_required(login_url='login')
def export_analytics_report(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to export analytics.")
        
    allowed_shops = get_user_shops(request.user)
    metrics = build_dashboard_metrics(allowed_shops=allowed_shops)
    
    data = []
    for dept_name, pct in metrics.get('department_compliance', {}).items():
        data.append({
            'Metric Type': 'Department Compliance',
            'Name': dept_name,
            'Value': f"{pct}%",
        })
    for shop_name, pct in metrics.get('shop_compliance', {}).items():
        data.append({
            'Metric Type': 'Shop Compliance',
            'Name': shop_name,
            'Value': f"{pct}%",
        })
    for status_name, count in metrics.get('status_distribution', {}).items():
        data.append({
            'Metric Type': 'Status Distribution',
            'Name': status_name,
            'Value': count,
        })
        
    df = pd.DataFrame(data)
    if df.empty:
        df = pd.DataFrame(columns=['Metric Type', 'Name', 'Value'])
        
    fmt = request.GET.get('format', 'csv').lower()
    if fmt == 'pdf':
        buffer = export_dataframe_to_pdf(df, title='TNI Analytics Summary')
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = 'attachment; filename="analytics_report.pdf"'
        return response
    elif fmt in ('xlsx', 'excel'):
        buffer = export_dataframe_to_excel(df)
        response = HttpResponse(buffer.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = 'attachment; filename="analytics_report.xlsx"'
        return response
    else:
        response = HttpResponse(df.to_csv(index=False), content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="analytics_report.csv"'
        return response


@login_required(login_url='login')
def upload_history(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin')) or is_shop_head(request.user)):
        raise PermissionDenied("You do not have permission to view upload history.")

    batches = get_user_upload_batches(request.user).prefetch_related('uploaded_files').order_by('-created_at')
    form = TNIUploadForm()
    
    context = {
        'page_title': 'Upload History',
        'page_subtitle': 'Review uploads and manage data imports',
        'batches': batches,
        'form': form,
    }
    return render(request, 'upload_history.html', context)


@login_required(login_url='login')
def upload_preview(request, batch_id, uploaded_file_id):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin')) or is_shop_head(request.user)):
        raise PermissionDenied("You do not have permission to view upload previews.")

    batch = get_object_or_404(UploadBatch, pk=batch_id)
    if is_shop_head(request.user) and not is_admin_or_hr(request.user):
        if not get_user_upload_batches(request.user).filter(pk=batch.pk).exists():
            raise PermissionDenied("You do not have permission to view this upload preview.")

    uploaded_file = get_object_or_404(UploadedFile, pk=uploaded_file_id, batch=batch)
    
    try:
        workbook_preview = get_workbook_preview(uploaded_file.file.path)
    except Exception as e:
        messages.error(request, f"Error reading file preview: {str(e)}")
        workbook_preview = None
        
    context = {
        'page_title': 'Upload Preview',
        'page_subtitle': uploaded_file.original_name,
        'batch': batch,
        'uploaded_file': uploaded_file,
        'workbook_preview': workbook_preview,
    }
    return render(request, 'upload_preview.html', context)


@login_required(login_url='login')
def download_updated_excel(request, batch_id, uploaded_file_id):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin')) or is_shop_head(request.user)):
        raise PermissionDenied("You do not have permission to download files.")

    batch = get_object_or_404(UploadBatch, pk=batch_id)
    if is_shop_head(request.user) and not is_admin_or_hr(request.user):
        if not get_user_upload_batches(request.user).filter(pk=batch.pk).exists():
            raise PermissionDenied("You do not have permission to download this file.")

    uploaded_file = get_object_or_404(UploadedFile, pk=uploaded_file_id, batch=batch)
    
    try:
        content = export_updated_upload_workbook(batch, uploaded_file)
        response = HttpResponse(content, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="updated_{uploaded_file.original_name}"'
        return response
    except Exception as e:
        messages.error(request, f"Error exporting workbook: {str(e)}")
        return redirect('upload_history')


@login_required(login_url='login')
def upload_file(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to upload files.")
        
    if request.method == 'POST':
        form = TNIUploadForm(request.POST, request.FILES)
        if form.is_valid():
            uploaded_file = form.cleaned_data['file']
            original_name = form.cleaned_data['original_name']
            upload_year = form.cleaned_data['upload_year']
            
            batch = UploadBatch.objects.create(
                title=original_name,
                created_by=request.user,
                upload_year=upload_year,
                status=UploadBatch.STATUS_PROCESSING,
                approval_status='Approved',
            )
            
            uploaded_file_obj = UploadedFile.objects.create(
                batch=batch,
                original_name=uploaded_file.name,
                file=uploaded_file,
                uploaded_by=request.user,
            )
            
            try:
                result = apply_upload(uploaded_file_obj.file.path, batch)
                if result.get('errors') and result.get('processed') == 0:
                    messages.error(request, f"Upload failed: {result['errors'][0]}")
                else:
                    messages.success(request, f"Successfully uploaded and processed {result['processed']} records.")
            except Exception as e:
                batch.status = UploadBatch.STATUS_FAILED
                batch.remarks = str(e)
                batch.save()
                messages.error(request, f"Error processing file: {str(e)}")
                
            return redirect('upload_history')
    else:
        form = TNIUploadForm()
        
    return render(request, 'upload_history.html', {'form': form, 'batches': UploadBatch.objects.all().order_by('-created_at')})


@login_required(login_url='login')
def upload_delete(request, batch_id):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to delete uploads.")
        
    batch = get_object_or_404(UploadBatch, pk=batch_id)
    if request.method == 'POST':
        Attendance.objects.filter(upload_batch=batch).delete()
        EmployeeTraining.objects.filter(upload_batch=batch).delete()
        
        for f in batch.uploaded_files.all():
            try:
                if f.file and os.path.exists(f.file.path):
                    os.remove(f.file.path)
            except Exception:
                pass
            f.delete()
            
        batch.delete()
        messages.success(request, "Upload batch deleted successfully.")
        
    return redirect('upload_history')


@login_required(login_url='login')
def upload_commit(request, batch_id, uploaded_file_id):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to commit uploads.")
        
    batch = get_object_or_404(UploadBatch, pk=batch_id)
    uploaded_file = get_object_or_404(UploadedFile, pk=uploaded_file_id, batch=batch)
    
    if request.method == 'POST':
        try:
            sync_workbook_changes(batch, uploaded_file)
            batch.status = UploadBatch.STATUS_COMPLETED
            batch.save()
            messages.success(request, "Upload batch committed successfully.")
        except Exception as e:
            messages.error(request, f"Error committing upload: {str(e)}")
            
    return redirect('upload_history')


@login_required(login_url='login')
def view_upload_analytics(request, batch_id):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to view upload analytics.")
        
    batch = get_object_or_404(UploadBatch, pk=batch_id)
    
    # Read filter parameters from GET
    selected_training = request.GET.get('training', '')
    selected_employee = request.GET.get('employee', '')
    selected_psa = request.GET.get('psa', '')
    selected_status = request.GET.get('status', '')
    
    # Build analytics dynamically from this batch
    from dashboard.analytics import build_dashboard_metrics
    analytics = build_dashboard_metrics(
        batch=batch,
        training=int(selected_training) if selected_training else None,
        employee=int(selected_employee) if selected_employee else None,
        psa=int(selected_psa) if selected_psa else None,
        status=selected_status if selected_status else None,
    )
    
    # Build filter options from EmployeeTraining records linked to this batch
    batch_trainings = EmployeeTraining.objects.filter(upload_batch=batch).select_related(
        'employee', 'training', 'employee__psa'
    )
    
    psa_options = list(
        batch_trainings.values_list('employee__psa__id', 'employee__psa__name')
        .distinct()
        .exclude(employee__psa__id__isnull=True)
    )
    psa_options = [{'id': pid, 'name': pname} for pid, pname in psa_options if pid is not None]
    
    employee_options = list(
        batch_trainings.values_list('employee__id', 'employee__name')
        .distinct()
    )
    employee_options = [{'id': eid, 'name': ename} for eid, ename in employee_options]
    
    training_options = list(
        batch_trainings.values_list('training__id', 'training__name')
        .distinct()
    )
    training_options = [{'id': tid, 'name': tname} for tid, tname in training_options]
    
    status_options = list(
        batch_trainings.values_list('status', flat=True)
        .distinct()
        .exclude(status__isnull=True)
    )
    
    # Merge filter options into analytics dict
    analytics['psa_options'] = psa_options
    analytics['employee_options'] = employee_options
    analytics['training_options'] = training_options
    analytics['status_options'] = status_options
    
    context = {
        'page_title': 'Upload Analytics',
        'page_subtitle': batch.title,
        'batch': batch,
        'analytics': analytics,
        'selected_training': selected_training,
        'selected_employee': selected_employee,
        'selected_psa': selected_psa,
        'selected_status': selected_status,
    }
    return render(request, 'upload_analytics.html', context)


@login_required(login_url='login')
def approve_upload(request, batch_id):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to approve uploads.")
        
    batch = get_object_or_404(UploadBatch, pk=batch_id)
    if request.method == 'POST':
        try:
            uploaded_file_obj = batch.uploaded_files.first()
            if not uploaded_file_obj:
                raise ValueError("No file attached to this batch.")
                
            if batch.upload_type == 'Attendance':
                from dashboard.services import process_attendance_upload_batch
                process_attendance_upload_batch(batch, uploaded_file_obj)
            else:
                from dashboard.services import apply_upload
                allowed_shops = None
                result = apply_upload(uploaded_file_obj.file.path, batch, allowed_shops=allowed_shops)
                if result.get('errors') and result.get('processed') == 0:
                    raise ValueError(result['errors'][0])
                    
            batch.approval_status = 'Approved'
            batch.status = UploadBatch.STATUS_COMPLETED
            batch.save(update_fields=['approval_status', 'status'])
            if batch.created_by:
                _create_notification(
                    sender=request.user,
                    user=batch.created_by,
                    title='Upload Approved',
                    message=f"Your {'attendance' if batch.upload_type == 'Attendance' else 'TNI'} upload batch '{batch.title}' has been approved and processed.",
                    link=reverse('upload_history'),
                    notification_type=Notification.NotificationType.INFORMATION,
                    priority=Notification.Priority.MEDIUM,
                )
            messages.success(request, f"Upload batch '{batch.title}' approved successfully.")
            
        except Exception as e:
            batch.status = UploadBatch.STATUS_FAILED
            batch.remarks = str(e)
            batch.save(update_fields=['status', 'remarks'])
            messages.error(request, f"Failed to process upload during approval: {str(e)}")
            
    return redirect('upload_history')


@login_required(login_url='login')
def reject_upload(request, batch_id):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to reject uploads.")
        
    batch = get_object_or_404(UploadBatch, pk=batch_id)
    if request.method == 'POST':
        rejection_reason = request.POST.get('remarks', '')
        batch.approval_status = 'Rejected'
        batch.status = UploadBatch.STATUS_FAILED
        batch.rejection_reason = rejection_reason
        batch.save(update_fields=['approval_status', 'status', 'rejection_reason'])
        if batch.created_by:
            _create_notification(
                sender=request.user,
                user=batch.created_by,
                title='Upload Rejected',
                message=f"Your {'attendance' if batch.upload_type == 'Attendance' else 'TNI'} upload batch '{batch.title}' has been rejected. Reason: {rejection_reason or 'No reason provided.'}",
                link=reverse('upload_history'),
                notification_type=Notification.NotificationType.WARNING,
                priority=Notification.Priority.HIGH,
            )
        messages.success(request, f"Upload batch '{batch.title}' rejected successfully.")
        
    return redirect('upload_history')


@login_required(login_url='login')
def delete_report(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin')) or report.generated_by == request.user):
        raise PermissionDenied("You do not have permission to delete this report.")
        
    can_manage_reports = request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))
    redirect_name = 'report_list' if can_manage_reports else 'user_report_list'

    if request.method == 'POST':
        import os
        try:
            if report.file_path and os.path.exists(report.file_path.path):
                os.remove(report.file_path.path)
        except Exception:
            pass
        report.delete()
        messages.success(request, "Report deleted successfully.")
        
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'success': True})
        
    return redirect(redirect_name)


@login_required(login_url='login')
def report_view(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin')) or report.generated_by == request.user):
        raise PermissionDenied("You do not have permission to view this report.")
        
    import os
    total_rows = 0
    total_cols = 0
    table_data = ""
    fmt = report.export_format.lower()
    
    report_type = "PDF"
    if fmt == 'csv':
        report_type = "CSV"
    elif fmt in ('xlsx', 'excel'):
        report_type = "Excel"
        
    try:
        if fmt == 'pdf':
            total_rows = "N/A"
            total_cols = "N/A"
            table_data = "<em>PDF preview is not available in browser. Please download the file to view.</em>"
        elif fmt == 'csv':
            df = pd.read_csv(report.file_path.path)
            total_rows = len(df)
            total_cols = len(df.columns)
            table_data = df.head(50).to_html(classes='table table-striped table-hover mb-0', index=False)
        else:
            df = pd.read_excel(report.file_path.path)
            total_rows = len(df)
            total_cols = len(df.columns)
            table_data = df.head(50).to_html(classes='table table-striped table-hover mb-0', index=False)
    except Exception as e:
        total_rows = "Error"
        total_cols = "Error"
        table_data = f"<div class='alert alert-danger'>Error parsing report file: {str(e)}</div>"
        
    context = {
        'page_title': 'View Report',
        'page_subtitle': report.title,
        'report': report,
        'report_type': report_type,
        'total_rows': total_rows,
        'total_cols': total_cols,
        'table_data': table_data,
    }
    return render(request, 'report_view.html', context)


@login_required(login_url='login')
def report_download(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin')) or report.generated_by == request.user):
        raise PermissionDenied("You do not have permission to download this report.")
        
    import os
    from django.http import FileResponse
    path = report.file_path.path
    response = FileResponse(open(path, 'rb'))
    
    fmt = report.export_format.lower()
    if fmt == 'pdf':
        response['Content-Type'] = 'application/pdf'
    elif fmt == 'csv':
        response['Content-Type'] = 'text/csv'
    else:
        response['Content-Type'] = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        
    ext = 'pdf' if fmt == 'pdf' else ('csv' if fmt == 'csv' else 'xlsx')
    if request.GET.get('inline') == 'true':
        response['Content-Disposition'] = f'inline; filename="tni_report_{report.pk}.{ext}"'
    else:
        response['Content-Disposition'] = f'attachment; filename="tni_report_{report.pk}.{ext}"'
    return response


@login_required(login_url='login')
def analytics(request):
    allowed_shops = get_user_shops(request.user)
    metrics = build_dashboard_metrics(allowed_shops=allowed_shops)
    
    # Shop compliance
    shops_qs = Shop.objects.filter(id__in=[s.id for s in allowed_shops]) if allowed_shops else Shop.objects.all()
    shop_compliance = {}
    for shop in shops_qs:
        shop_compliance[shop.name] = shop.compliance_percentage
    sorted_shops = sorted(shop_compliance.items(), key=lambda x: x[1], reverse=True)
    shop_labels = [s[0] for s in sorted_shops]
    shop_values = [s[1] for s in sorted_shops]
    
    # Top pending trainings
    top_pending = (
        EmployeeTraining.objects.filter(status='Pending', employee__shop__in=shops_qs)
        .values('training__name')
        .annotate(count=Count('id'))
        .order_by('-count')[:5]
    )
    top_pending_trainings = [{'training': item['training__name'], 'count': item['count']} for item in top_pending]
    
    # Lowest compliance employees
    employees_qs = Employee.objects.filter(shop__in=shops_qs)
    emp_compliance = []
    for emp in employees_qs[:20]:
        total = EmployeeTraining.objects.filter(employee=emp).count()
        completed = EmployeeTraining.objects.filter(employee=emp, status='Completed').count()
        pct = round((completed / total) * 100, 2) if total > 0 else 0
        emp_compliance.append({'employee': emp.name, 'compliance': pct})
    compliance_ranking = sorted(emp_compliance, key=lambda x: x['compliance'])[:5]
    
    context = {
        'page_title': 'Analytics',
        'page_subtitle': 'Review training compliance analytics',
        'compliance_percentage': metrics.get('compliance_percentage', 0),
        'pending_trainings': metrics.get('pending_trainings', 0),
        'overdue_trainings': metrics.get('overdue_trainings', 0),
        'training_gap_count': metrics.get('training_gap_count', 0),
        'status_labels_json': json.dumps(['Completed', 'Pending', 'Not Assigned']),
        'status_values_json': json.dumps([
            metrics.get('completed_trainings', 0),
            metrics.get('pending_trainings', 0),
            metrics.get('not_assigned_trainings', 0)
        ]),
        'department_labels_json': json.dumps(metrics.get('department_labels', [])),
        'department_values_json': json.dumps(metrics.get('department_values', [])),
        'shop_labels_json': json.dumps(shop_labels),
        'shop_values_json': json.dumps(shop_values),
        'trend_labels_json': json.dumps(metrics.get('trend_labels', [])),
        'trend_values_json': json.dumps(metrics.get('trend_values', [])),
        'top_pending_trainings': top_pending_trainings,
        'compliance_ranking': compliance_ranking,
    }
    return render(request, 'analytics.html', context)


@login_required(login_url='login')
def training_assign(request):
    return _placeholder_view(request, 'training_assign.html', 'Training Assignment', 'Assign training programs')


@login_required(login_url='login')
def training_remove(request, training_id):
    return redirect('training_list')


@login_required(login_url='login')
def attendance_upload(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to upload attendance.")
        
    if request.method == 'POST':
        form = AttendanceUploadForm(request.POST, request.FILES)
        if form.is_valid():
            uploaded_file = form.cleaned_data['file']
            batch_name = form.cleaned_data['batch_name']
            upload_year = int(form.cleaned_data['upload_year'])
            
            try:
                if uploaded_file.name.lower().endswith('.csv'):
                    df = pd.read_csv(uploaded_file)
                else:
                    df = pd.read_excel(uploaded_file)
                    
                df = df.fillna('')
                
                def normalize_header(header):
                    if header is None:
                        return ''
                    return str(header).strip().lower().replace('-', '_').replace(' ', '_')
                    
                headers = {normalize_header(col): col for col in df.columns}
                def lookup(column):
                    return headers.get(normalize_header(column))
                    
                required_columns = ['t_no', 'employee_name', 'psa', 'grade', 'training_name', 'training_date', 'attendance_status', 'duration_hours', 'trainer_name']
                missing = [col for col in required_columns if lookup(col) is None]
                if missing:
                    raise ValueError(f'Missing columns: {", ".join(missing)}.')
                    
                t_nos = [str(row.get(lookup('t_no') or '', '')).strip() for _, row in df.iterrows() if str(row.get(lookup('t_no') or '', '')).strip()]
                employees_in_db = {emp.t_number: emp for emp in Employee.objects.filter(t_number__in=t_nos)}
                
                validation_errors = []
                for index, row in df.iterrows():
                    row_num = index + 2
                    t_no = str(row.get(lookup('t_no') or '', '')).strip()
                    if not t_no:
                        validation_errors.append(f"Row {row_num}: missing T_No.")
                        continue
                    emp = employees_in_db.get(t_no)
                    if not emp:
                        validation_errors.append(f"Row {row_num}: Employee with T Number '{t_no}' not found in database.")
                        
                if validation_errors:
                    for err in validation_errors[:10]:
                        messages.error(request, err)
                    return render(request, 'attendance_upload.html', {'form': form})
                    
                batch = UploadBatch.objects.create(
                    title=batch_name,
                    created_by=request.user,
                    upload_year=upload_year,
                    status=UploadBatch.STATUS_COMPLETED,
                    approval_status='Approved',
                    total_records=0,
                )
                
                processed = 0
                for index, row in df.iterrows():
                    t_no = str(row.get(lookup('t_no') or '', '')).strip()
                    employee = employees_in_db.get(t_no)
                    training_name = str(row.get(lookup('training_name') or '', '')).strip()
                    status = normalize_attendance_status(row.get(lookup('attendance_status') or ''))
                    duration = row.get(lookup('duration_hours') or 0, 0)
                    trainer = str(row.get(lookup('trainer_name') or '', '')).strip()
                    location = str(row.get(lookup('location') or '', '')).strip()
                    date_value = row.get(lookup('training_date') or '')
                    
                    training_date = None
                    try:
                        parsed_date = pd.to_datetime(date_value, errors='coerce')
                        if not pd.isna(parsed_date):
                            training_date = parsed_date.date()
                    except Exception:
                        pass
                        
                    training, _ = TrainingProgram.objects.get_or_create(name=training_name, defaults={'is_active': True})
                    
                    att_defaults = {
                        'attendance_status': status,
                        'duration_hours': float(duration) if duration not in ('', None) else 0,
                        'trainer_name': trainer,
                    }
                    try:
                        Attendance._meta.get_field('location')
                        att_defaults['location'] = location
                    except Exception:
                        pass
                        
                    att_obj, _ = Attendance.objects.update_or_create(
                        employee=employee,
                        training=training,
                        training_date=training_date,
                        defaults={
                            **att_defaults,
                            'upload_batch': batch,
                            'approval_status': 'Approved',
                        }
                    )
                    
                    sync_attendance_to_master_workbooks(att_obj)
                    
                    EmployeeTraining.objects.update_or_create(
                        employee=employee,
                        training=training,
                        defaults={
                            'status': status,
                            'completion_percentage': 100.0 if status == 'Completed' else 0.0,
                            'completion_date': training_date,
                            'upload_batch': batch,
                        }
                    )
                    processed += 1
                    
                batch.total_records = processed
                batch.processed_at = timezone.now()
                batch.save(update_fields=['total_records', 'processed_at'])
                
                UploadedFile.objects.create(
                    batch=batch,
                    original_name=uploaded_file.name,
                    file=uploaded_file,
                    uploaded_by=request.user,
                )
                
                messages.success(request, f"Attendance data uploaded and approved successfully. Processed {processed} records.")
                return redirect('upload_history')
                
            except Exception as e:
                messages.error(request, f"Error processing file: {str(e)}")
    else:
        form = AttendanceUploadForm()
        
    return render(request, 'attendance_upload.html', {'form': form})


@login_required(login_url='login')
def attendance_template_download(request):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Attendance Template"
    headers = [
        "T_No",
        "Employee_Name",
        "PSA",
        "Grade",
        "Training_Name",
        "Training_Date",
        "Attendance_Status",
        "Duration_Hours",
        "Trainer_Name"
    ]
    ws.append(headers)
    for col in ws.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = openpyxl.utils.get_column_letter(col[0].column)
        ws.column_dimensions[col_letter].width = max(max_len + 3, 15)
        
    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = 'attachment; filename="attendance_template.xlsx"'
    wb.save(response)
    return response


@login_required(login_url='login')
def attendance_update(request, attendance_id):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to edit attendance records.")
        
    attendance = get_object_or_404(Attendance, pk=attendance_id)
    if request.method == 'POST':
        try:
            data = json.loads(request.body.decode('utf-8'))
        except Exception:
            data = request.POST
            
        attendance.attendance_status = data.get('attendance_status', attendance.attendance_status)
        
        duration = data.get('duration_hours')
        if duration is not None:
            attendance.duration_hours = float(duration)
            
        attendance.trainer_name = data.get('trainer_name', attendance.trainer_name)
        
        try:
            Attendance._meta.get_field('location')
            attendance.location = data.get('location', attendance.location)
        except Exception:
            pass
            
        attendance.save()
        
        if attendance.approval_status == 'Approved':
            EmployeeTraining.objects.update_or_create(
                employee=attendance.employee,
                training=attendance.training,
                defaults={
                    'status': attendance.attendance_status,
                    'completion_percentage': 100.0 if attendance.attendance_status == 'Completed' else 0.0,
                    'completion_date': attendance.training_date,
                    'upload_batch': attendance.upload_batch,
                }
            )
            
        return JsonResponse({'success': True})
        
    return redirect('attendance_list')


@login_required(login_url='login')
def attendance_delete(request, attendance_id):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to delete attendance records.")
        
    attendance = get_object_or_404(Attendance, pk=attendance_id)
    if request.method == 'POST':
        attendance.delete()
        messages.success(request, "Attendance record deleted successfully.")
        
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'success': True})
        
    return redirect('attendance_list')


@login_required(login_url='login')
def attendance_list(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to view attendance records.")
        
    attendance_qs = Attendance.objects.filter(upload_batch__isnull=False).select_related('employee', 'training', 'upload_batch').order_by('-training_date')
    
    shop_id = request.GET.get('shop')
    if shop_id:
        attendance_qs = attendance_qs.filter(employee__shop_id=shop_id)
        
    completed_count = attendance_qs.filter(attendance_status='Completed').count()
    pending_count = attendance_qs.filter(attendance_status='Pending').count()
    
    paginator = Paginator(attendance_qs, 25)
    page = request.GET.get('page', 1)
    page_obj = paginator.get_page(page)
    
    context = {
        'page_title': 'Attendance Records',
        'page_subtitle': 'Review uploaded attendance records',
        'attendance': page_obj.object_list,
        'page_obj': page_obj,
        'shops': Shop.objects.all().order_by('name'),
        'selected_shop': shop_id or '',
        'completed_count': completed_count,
        'pending_count': pending_count,
    }
    return render(request, 'attendance_list.html', context)


@login_required(login_url='login')
def analytics_shop(request, pk):
    shop = get_object_or_404(Shop, pk=pk)
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        assigned = get_user_shops(request.user)
        if shop not in assigned:
            raise PermissionDenied("You do not have permission to view this shop's analytics.")
            
    employees = Employee.objects.filter(shop=shop)
    employee_count = employees.count()
    trainings = TrainingProgram.objects.filter(is_active=True)
    training_count = trainings.count()
    
    total_trainings_records = EmployeeTraining.objects.filter(employee__shop=shop)
    completed_trainings = total_trainings_records.filter(status='Completed').count()
    
    training_stats = []
    for t in trainings:
        tot = total_trainings_records.filter(training=t).count()
        comp = total_trainings_records.filter(training=t, status='Completed').count()
        rate = round((comp / tot) * 100, 2) if tot > 0 else 0
        training_stats.append({
            'training': t.name,
            'total': tot,
            'completed': comp,
            'completion_rate': rate
        })
        
    subshop_stats = []
    for ss in shop.subshops.all():
        ss_emps = employees.filter(subshop=ss)
        tot = EmployeeTraining.objects.filter(employee__subshop=ss).count()
        comp = EmployeeTraining.objects.filter(employee__subshop=ss, status='Completed').count()
        compliance = round((comp / tot) * 100, 2) if tot > 0 else 0
        subshop_stats.append({
            'subshop': ss.name,
            'employee_count': ss_emps.count(),
            'compliance': compliance
        })
        
    context = {
        'page_title': f'{shop.name} Analytics',
        'page_subtitle': 'Shop Analytics & Compliance Metrics',
        'shop': shop,
        'employee_count': employee_count,
        'training_count': training_count,
        'completed_trainings': completed_trainings,
        'compliance_percentage': shop.compliance_percentage,
        'training_stats': training_stats,
        'subshop_stats': subshop_stats,
    }
    return render(request, 'analytics_shop.html', context)


@login_required(login_url='login')
def analytics_subshop(request, pk):
    subshop = get_object_or_404(SubShop, pk=pk)
    shop = subshop.shop
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        assigned = get_user_shops(request.user)
        if shop not in assigned:
            raise PermissionDenied("You do not have permission to view this subshop's analytics.")
            
    employees = Employee.objects.filter(subshop=subshop)
    employee_count = employees.count()
    
    records = EmployeeTraining.objects.filter(employee__subshop=subshop)
    total_training_records = records.count()
    completed_trainings = records.filter(status='Completed').count()
    pending_trainings = records.filter(status='Pending').count()
    compliance_percentage = subshop.compliance_percentage
    
    context = {
        'page_title': f'{subshop.name} Analytics',
        'page_subtitle': 'Subshop Analytics & Compliance Metrics',
        'subshop': subshop,
        'shop': shop,
        'employee_count': employee_count,
        'total_training_records': total_training_records,
        'completed_trainings': completed_trainings,
        'pending_trainings': pending_trainings,
        'compliance_percentage': compliance_percentage,
    }
    return render(request, 'analytics_subshop.html', context)


@login_required(login_url='login')
def analytics_employee(request, pk):
    employee = get_object_or_404(Employee, pk=pk)
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        assigned = get_user_shops(request.user)
        if employee.shop not in assigned:
            raise PermissionDenied("You do not have permission to view this employee's analytics.")
            
    trainings = EmployeeTraining.objects.filter(employee=employee).select_related('training')
    assigned_trainings = trainings.count()
    completed_trainings = trainings.filter(status='Completed').count()
    pending_trainings = trainings.filter(status='Pending').count()
    
    completion_percentage = 0.0
    if assigned_trainings > 0:
        completion_percentage = round((completed_trainings / assigned_trainings) * 100, 2)
        
    context = {
        'page_title': f'{employee.name} Analytics',
        'page_subtitle': 'Employee Analytics & Training Progress',
        'employee': employee,
        'assigned_trainings': assigned_trainings,
        'completed_trainings': completed_trainings,
        'pending_trainings': pending_trainings,
        'completion_percentage': completion_percentage,
        'trainings': trainings,
    }
    return render(request, 'analytics_employee.html', context)


@login_required(login_url='login')
def report_list(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to view reports.")
        
    selected_report_type = request.GET.get('report_type', '')
    selected_batch = request.GET.get('batch', '')
    selected_upload_year = request.GET.get('upload_year', '')
    selected_training = request.GET.get('training', '')
    selected_psa = request.GET.get('psa', '')
    selected_grade = request.GET.get('grade', '')
    selected_employee = request.GET.get('employee', '')
    selected_status = request.GET.get('status', '')
    selected_shop = request.GET.get('shop', '')

    reports = Report.objects.all().select_related('generated_by').order_by('-generated_at')

    if selected_report_type:
        reports = reports.filter(report_type=selected_report_type)
    if selected_batch and selected_batch.isdigit():
        reports = reports.filter(applied_filters__batch=int(selected_batch))
    if selected_upload_year and selected_upload_year.isdigit():
        reports = reports.filter(applied_filters__upload_year=int(selected_upload_year))
    if selected_training and selected_training.isdigit():
        reports = reports.filter(training_id=int(selected_training))
    if selected_psa and selected_psa.isdigit():
        reports = reports.filter(applied_filters__psa=int(selected_psa))
    if selected_grade:
        reports = reports.filter(applied_filters__grade=selected_grade)
    if selected_employee and selected_employee.isdigit():
        reports = reports.filter(employee_id=int(selected_employee))
    if selected_status:
        reports = reports.filter(applied_filters__status=selected_status)
    if selected_shop and selected_shop.isdigit():
        reports = reports.filter(shop_id=int(selected_shop))

    paginator = Paginator(reports, 25)
    page = request.GET.get('page', 1)
    page_obj = paginator.get_page(page)
    
    filter_options = get_report_filter_options(allowed_shops=None)
    has_uploaded_data = bool(
        UploadBatch.objects.filter(
            approval_status='Approved',
            status=UploadBatch.STATUS_COMPLETED,
            upload_type__in=['TNI', 'Attendance'],
        ).exists()
    )
    
    context = {
        'page_title': 'Reports',
        'page_subtitle': 'Manage and generate training compliance reports',
        'page_obj': page_obj,
        'reports': page_obj.object_list,
        'has_uploaded_data': has_uploaded_data,
        'batches': filter_options['batches'],
        'upload_years': filter_options['upload_years'],
        'trainings': filter_options['trainings'],
        'psas': filter_options['psas'],
        'grades': filter_options['grades'],
        'employees': filter_options['employees'],
        'status_choices': filter_options['status_choices'],
        'shops': Shop.objects.all().order_by('name'),
        'report_type_choices': Report.REPORT_TYPE_CHOICES,
        'selected_report_type': request.GET.get('report_type', ''),
        'selected_batch': request.GET.get('batch', ''),
        'selected_upload_year': request.GET.get('upload_year', ''),
        'selected_training': request.GET.get('training', ''),
        'selected_psa': request.GET.get('psa', ''),
        'selected_grade': request.GET.get('grade', ''),
        'selected_employee': request.GET.get('employee', ''),
        'selected_status': request.GET.get('status', ''),
        'selected_shop': request.GET.get('shop', ''),
    }
    return render(request, 'report_list.html', context)


@login_required(login_url='login')
def report_generate(request):
    can_manage_reports = request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))
    if not can_manage_reports:
        # Allow authenticated users to generate reports from the shared portal UI while keeping the history scoped to their own account.
        if not request.user.is_authenticated:
            raise PermissionDenied("You do not have permission to generate reports.")

    from dashboard.services import generate_report_file, get_report_data
        
    fmt = request.GET.get('format', 'pdf').lower()
    if fmt not in ('pdf', 'xlsx', 'excel', 'csv'):
        fmt = 'pdf'
        
    db_format = 'PDF'
    if fmt == 'csv':
        db_format = 'CSV'
    elif fmt in ('xlsx', 'excel'):
        db_format = 'Excel'
        
    filters = {
        'batch': request.GET.get('batch', '') or None,
        'upload_year': request.GET.get('upload_year', '') or None,
        'training': request.GET.get('training', '') or None,
        'psa': request.GET.get('psa', '') or None,
        'grade': request.GET.get('grade', '') or None,
        'employee': request.GET.get('employee', '') or None,
        'status': request.GET.get('status', '') or None,
        'shop': request.GET.get('shop', '') or None,
    }
    
    normalized_filters = {}
    for key in ('batch', 'training', 'psa', 'employee', 'shop'):
        value = filters.get(key)
        if value and str(value).isdigit():
            normalized_filters[key] = int(value)
    if filters.get('upload_year') and str(filters['upload_year']).isdigit():
        normalized_filters['upload_year'] = int(filters['upload_year'])
    if filters.get('grade'):
        normalized_filters['grade'] = filters['grade']
    if filters.get('status'):
        normalized_filters['status'] = filters['status']
        
    redirect_name = 'report_list' if can_manage_reports else 'user_report_list'
    try:
        filtered_data = get_report_data(**normalized_filters)
    except Exception as e:
        messages.error(request, f"Error preparing report filters: {str(e)}")
        return redirect(f"{reverse(redirect_name)}?{request.GET.urlencode()}")
        
    if filtered_data.get('total_employees', 0) == 0 and filtered_data.get('total_trainings', 0) == 0:
        messages.error(request, "No records found for the selected filters.")
        return redirect(f"{reverse(redirect_name)}?{request.GET.urlencode()}")
        
    try:
        report_type = request.GET.get('report_type', 'Summary') or 'Summary'
        batch_title = ''
        if normalized_filters.get('batch'):
            batch_obj = UploadBatch.objects.filter(pk=normalized_filters['batch']).first()
            if batch_obj:
                batch_title = batch_obj.title
                
        title = f"TNI Report - {db_format}"
        if batch_title:
            title = f"{batch_title} Report"
        elif normalized_filters:
            title += " (Filtered)"
            
        report = Report.objects.create(
            report_type=report_type,
            export_format=db_format,
            title=title,
            generated_by=request.user,
        )
        generate_report_file(report, report_type=report_type, filters=normalized_filters)
        
        # Log audit
        log_employee_action(
            request,
            action="REPORT_GENERATE",
            description=f"Generated report '{report.title}' ({db_format})",
            module="Reports"
        )
        if request.user:
            _create_notification(
                sender=request.user,
                user=request.user,
                title='Report Generated',
                message=f"Your {db_format} report '{report.title}' was generated successfully.",
                link=reverse(redirect_name),
                notification_type=Notification.NotificationType.INFORMATION,
                priority=Notification.Priority.MEDIUM,
            )
        messages.success(request, f"{db_format} Report generated successfully.")
    except Exception as e:
        messages.error(request, f"Error generating report: {str(e)}")

    return redirect(f"{reverse(redirect_name)}?{request.GET.urlencode()}")


def _get_user_role(user):
    try:
        if user.is_superuser:
            return 'Admin'
        profile = getattr(user, 'profile', None)
        return getattr(profile, 'role', 'Employee') or 'Employee'
    except Exception:
        return 'Employee'


def _get_user_notifications(user):
    user_role = _get_user_role(user)
    now = timezone.now()
    notifications = Notification.objects.filter(
        Q(expires_at__gt=now) | Q(expires_at__isnull=True)
    )

    if user.is_superuser or user_role in ('Admin', 'HR', 'HR Admin'):
        return notifications.order_by('-created_at')

    assigned_psa = getattr(getattr(user, 'profile', None), 'assigned_psa', None)
    qs = notifications.filter(
        Q(recipient_scope=Notification.RecipientScope.ALL) |
        Q(user=user) |
        Q(recipient_role__iexact=user_role)
    )
    if assigned_psa is not None:
        qs = qs.filter(
            Q(recipient_scope=Notification.RecipientScope.ALL) |
            Q(user=user) |
            Q(recipient_scope=Notification.RecipientScope.PSA, psa=assigned_psa) |
            Q(recipient_role__iexact=user_role)
        )
    return qs.order_by('-created_at')


def _get_shop_head_users():
    return User.objects.filter(
        is_active=True,
    ).order_by('username')


@login_required(login_url='login')
def notification_list(request):
    can_manage = is_admin_or_hr(request.user)
    shop_heads = _get_shop_head_users()
    create_form = NotificationCreateForm(shop_heads=shop_heads)

    if request.method == 'POST':
        if not can_manage:
            raise PermissionDenied
        create_form = NotificationCreateForm(request.POST, shop_heads=shop_heads)
        if create_form.is_valid():
            title = create_form.cleaned_data['title']
            message = create_form.cleaned_data['message']
            notification_type = create_form.cleaned_data['notification_type']
            priority = create_form.cleaned_data['priority']
            recipient_scope = create_form.cleaned_data['recipient_scope']
            recipients = create_form.cleaned_data['recipients']
            psa = create_form.cleaned_data.get('psa')
            expires_at = create_form.cleaned_data['expires_at']
            sender = request.user

            if recipient_scope == 'selected':
                created_count = _create_notification(
                    sender=sender,
                    title=title,
                    message=message,
                    notification_type=notification_type,
                    priority=priority,
                    expires_at=expires_at,
                    recipient_scope='selected',
                    recipients=recipients,
                    recipient_role='Selected Users',
                )
                messages.success(request, f"Notification sent to {len(list(recipients)) if hasattr(recipients, '__len__') else 0} user(s).")
            elif recipient_scope == 'psa':
                _create_notification(
                    sender=sender,
                    title=title,
                    message=message,
                    notification_type=notification_type,
                    priority=priority,
                    expires_at=expires_at,
                    recipient_scope='psa',
                    psa=psa,
                    recipient_role='PSA Filtered',
                )
                messages.success(request, f"Notification sent to users assigned to PSA '{psa}'.")
            else:
                _create_notification(
                    sender=sender,
                    title=title,
                    message=message,
                    notification_type=notification_type,
                    priority=priority,
                    expires_at=expires_at,
                    recipient_scope='all',
                    recipient_role='All Users',
                )
                messages.success(request, "Notification broadcast to all users.")

            return redirect('notification_list')

    qs = _get_user_notifications(request.user)
    q = request.GET.get('q', '').strip()
    notification_type = request.GET.get('notification_type', '').strip()
    recipient_id = request.GET.get('recipient', '').strip()
    status = request.GET.get('status', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()

    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(message__icontains=q))
    if notification_type:
        qs = qs.filter(notification_type=notification_type)
    if status == 'read':
        qs = qs.filter(is_read=True)
    elif status == 'unread':
        qs = qs.filter(is_read=False)
    if recipient_id:
        if recipient_id.isdigit():
            qs = qs.filter(user__id=int(recipient_id))
    if start_date:
        try:
            start = datetime.strptime(start_date, '%Y-%m-%d').date()
            qs = qs.filter(created_at__date__gte=start)
        except ValueError:
            pass
    if end_date:
        try:
            end = datetime.strptime(end_date, '%Y-%m-%d').date()
            qs = qs.filter(created_at__date__lte=end)
        except ValueError:
            pass

    paginator = Paginator(qs, 20)
    page = paginator.get_page(request.GET.get('page'))

    return render(request, 'notification_list.html', {
        'notifications': page,
        'unread_notifications_count': qs.filter(is_read=False).count(),
        'can_manage_notifications': can_manage,
        'create_form': create_form,
        'shop_heads': shop_heads,
        'filter_q': q,
        'filter_notification_type': notification_type,
        'filter_recipient': recipient_id,
        'filter_status': status,
        'filter_start_date': start_date,
        'filter_end_date': end_date,
    })


@require_POST
@login_required(login_url='login')
def delete_notification(request, pk):
    if not is_admin_or_hr(request.user):
        raise PermissionDenied
    notification = get_object_or_404(Notification, pk=pk)
    next_url = request.POST.get('next') or reverse('notification_list')
    notification.delete()
    messages.success(request, 'Notification deleted successfully.')
    return redirect(next_url)


@login_required(login_url='login')
def read_notification(request, pk):
    notification = get_object_or_404(_get_user_notifications(request.user), pk=pk)
    notification.mark_as_read()
    next_url = request.GET.get('next') or reverse('notification_list')
    return redirect(next_url)


@login_required(login_url='login')
def mark_all_notifications_read(request):
    qs = _get_user_notifications(request.user).filter(is_read=False)
    qs.update(is_read=True)
    return redirect('notification_list')


@login_required(login_url='login')
def file_list(request):
    return _placeholder_view(request, 'file_list.html', 'Files', 'Manage files')


@login_required(login_url='login')
def file_delete(request, pk):
    return redirect('file_list')


@login_required(login_url='login')
def activity_log(request):
    return _placeholder_view(request, 'activity_log.html', 'Activity Log', 'Review activity log')


@login_required(login_url='login')
def security_log(request):
    return _placeholder_view(request, 'security_log.html', 'Security Log', 'Review security log')


def get_user_role(user):
    try:
        if user.is_superuser:
            return 'Admin'
        profile = getattr(user, 'profile', None)
        return getattr(profile, 'role', 'Employee') or 'Employee'
    except Exception:
        return 'Employee'


def log_employee_action(request, action, employee=None, description='', shop=None, old_value='', new_value='', module='Employee Management'):
    role = get_user_role(request.user)
    return SystemAuditLog.objects.create(
        user=request.user,
        username_str=getattr(request.user, 'get_full_name', lambda: request.user.username)() or request.user.username,
        role=role,
        shop=shop or (employee.shop if employee else None),
        shop_str=(shop.name if shop else (employee.shop.name if employee and employee.shop else '')),
        module=module,
        action=action,
        description=description,
        old_value=old_value,
        new_value=new_value,
        ip_address=request.META.get('REMOTE_ADDR'),
    )


def notify_employee_change(request, employee, title, message, link=None, recipients=None):
    if recipients is None:
        recipients = []
        admins = User.objects.filter(is_active=True).filter(Q(is_superuser=True) | Q(profile__role__in=['Admin', 'HR', 'HR Admin'])).distinct()
        recipients.extend(list(admins))
        if employee and employee.shop:
            shop_heads = User.objects.filter(is_active=True, profile__role='Shop Head', profile__assigned_shops=employee.shop).distinct()
            recipients.extend(list(shop_heads))
        recipients.append(request.user)

    seen = set()
    final_recipients = []
    for recipient in recipients:
        if not recipient or recipient.pk in seen:
            continue
        seen.add(recipient.pk)
        final_recipients.append(recipient)

    for recipient in final_recipients:
        Notification.objects.create(
            sender=request.user,
            user=recipient,
            title=title,
            message=message,
            link=link or '',
            notification_type=Notification.NotificationType.TRAINING,
            priority=Notification.Priority.MEDIUM,
        )


# ==================== DASHBOARD ====================

@login_required(login_url='login')
def dashboard(request):
    """Main dashboard with KPIs, filters, and charts"""
    if is_shop_head(request.user) and not is_admin_or_hr(request.user):
        return redirect('shophead_dashboard')

    # read filter params from GET
    selected_training = request.GET.get('training', '')
    selected_employee = request.GET.get('employee', '')
    selected_psa = request.GET.get('psa', '')
    selected_status = request.GET.get('status', '')
    selected_batch = request.GET.get('batch', '')
    selected_from_year = request.GET.get('from_year', '')
    selected_to_year = request.GET.get('to_year', '')

    allowed_shops = get_user_shops(request.user)
    if is_admin_or_hr(request.user):
        allowed_shops = None
    else:
        try:
            if not allowed_shops.exists():
                allowed_shops = Shop.objects.none()
        except Exception:
            allowed_shops = Shop.objects.none()

    # resolve batch if provided
    batch_obj = None
    if selected_batch:
        try:
            batch_obj = UploadBatch.objects.get(pk=int(selected_batch))
        except Exception:
            batch_obj = None

    # parse year filters
    from_year = int(selected_from_year) if selected_from_year.isdigit() else None
    to_year = int(selected_to_year) if selected_to_year.isdigit() else None

    # call analytics builder to get filtered metrics
    metrics = build_dashboard_metrics(
        batch=batch_obj,
        training=int(selected_training) if selected_training else None,
        employee=int(selected_employee) if selected_employee else None,
        psa=int(selected_psa) if selected_psa else None,
        status=selected_status if selected_status else None,
        from_year=from_year,
        to_year=to_year,
        allowed_shops=allowed_shops,
    )

    # derive dynamic filter options from uploaded records only
    trainings = TrainingProgram.objects.filter(employee_trainings__isnull=False, is_active=True)
    employees = Employee.objects.filter(training_records__isnull=False)
    psas = PSA.objects.filter(employee__training_records__isnull=False)
    batches = UploadBatch.objects.filter(training_records__isnull=False)

    if not is_admin_or_hr(request.user):
        trainings = trainings.filter(employee_trainings__employee__shop__in=allowed_shops)
        employees = employees.filter(shop__in=allowed_shops)
        psas = psas.filter(employee__shop__in=allowed_shops)
        batches = batches.filter(training_records__employee__shop__in=allowed_shops)

    trainings = trainings.distinct().order_by('name')
    employees = employees.distinct().order_by('name')
    psas = psas.distinct().order_by('name')
    batches = batches.distinct().order_by('-created_at')[:20]

    available_years, financial_year_options = get_financial_year_filter_options()

    # recent uploads (filtered for Shop Head)
    recent_uploads = UploadBatch.objects.all()
    if not is_admin_or_hr(request.user):
        recent_uploads = recent_uploads.filter(training_records__employee__shop__in=allowed_shops)
    recent_uploads = recent_uploads.distinct().order_by('-created_at')[:5]

    allowed_status_choices = ['Completed', 'Pending', 'Not Assigned']
    if selected_status not in allowed_status_choices + ['All', '']:
        selected_status = ''

    total_employees = metrics.get('total_employees', 0)
    total_shops = metrics.get('total_shops', 0)
    total_psas = metrics.get('total_psas', 0)
    total_trainings = metrics.get('total_training_programs', 0)
    total_training_assignments = metrics.get('total_training_assignments', 0)
    completed_trainings = metrics.get('completed_trainings', 0)
    pending_trainings = metrics.get('pending_trainings', 0)
    not_assigned_trainings = metrics.get('not_assigned_trainings', 0)

    if allowed_shops is not None:
        total_attendance_today = Attendance.objects.filter(created_at__date=timezone.now().date(), employee__shop__in=allowed_shops).count()
    else:
        total_attendance_today = Attendance.objects.filter(created_at__date=timezone.now().date()).count()

    if allowed_shops is not None:
        pending_attendance_uploads = UploadBatch.objects.filter(approval_status='Pending', training_records__employee__shop__in=allowed_shops).distinct().count()
    else:
        pending_attendance_uploads = UploadBatch.objects.filter(approval_status='Pending').count()

    from users.models import UserProfile
    active_shop_heads = UserProfile.objects.filter(role='Shop Head', user__is_active=True).count()

    grade_query = Employee.objects.exclude(grade_band__isnull=True).exclude(grade_band='')
    if allowed_shops is not None:
        grade_query = grade_query.filter(shop__in=allowed_shops)
    total_grades = grade_query.values_list('grade_band', flat=True).distinct().count()

    context = {
        'page_title': 'Dashboard',
        'page_subtitle': 'Training Need Identification System',
        'total_employees': total_employees,
        'total_shops': total_shops,
        'total_psas': total_psas,
        'total_grades': total_grades,
        'total_trainings': total_trainings,
        'total_training_assignments': total_training_assignments,
        'completed_trainings': completed_trainings,
        'pending_trainings': pending_trainings,
        'not_assigned_trainings': not_assigned_trainings,
        'total_attendance_today': total_attendance_today,
        'pending_attendance_uploads': pending_attendance_uploads,
        'active_shop_heads': active_shop_heads,
        'trainings': trainings,
        'employees': employees,
        'psas': psas,
        'batches': batches,
        'status_choices': allowed_status_choices,
        'selected_training': selected_training,
        'selected_employee': selected_employee,
        'selected_psa': selected_psa,
        'selected_status': selected_status,
        'selected_batch': selected_batch,
        'selected_from_year': selected_from_year,
        'selected_to_year': selected_to_year,
        'available_years': available_years,
        'financial_year_options': financial_year_options,
        'status_pie_labels': json.dumps(metrics.get('status_pie_labels', [])),
        'status_pie_values': json.dumps(metrics.get('status_pie_values', [])),
        'compliance_percentage': metrics.get('compliance_percentage', 0),
        'recent_uploads': recent_uploads,
    }
    return render(request, 'home.html', context)


# ==================== SHOP MANAGEMENT ====================

@login_required(login_url='login')
def shop_list(request):
    """List all shops with search, filters, and pagination."""
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role == 'Admin')):
        raise PermissionDenied("You do not have permission to access shop management.")

    query = request.GET.get('q', '').strip()
    psa_id = request.GET.get('psa', '').strip()
    status = request.GET.get('status', '').strip()
    assigned_user_id = request.GET.get('assigned_user', '').strip()
    created_from = request.GET.get('created_from', '').strip()
    created_to = request.GET.get('created_to', '').strip()
    updated_from = request.GET.get('updated_from', '').strip()
    updated_to = request.GET.get('updated_to', '').strip()
    per_page = request.GET.get('per_page', '25')

    shops = Shop.objects.select_related('psa', 'created_by', 'updated_by').prefetch_related('employees', 'subshops').order_by('name')

    if query:
        shops = shops.filter(
            Q(name__icontains=query) |
            Q(shop_code__icontains=query) |
            Q(description__icontains=query) |
            Q(psa__name__icontains=query) |
            Q(created_by__username__icontains=query) |
            Q(updated_by__username__icontains=query) |
            Q(shop_profiles__user__username__icontains=query) |
            Q(shop_profiles__user__first_name__icontains=query) |
            Q(shop_profiles__user__last_name__icontains=query)
        ).distinct()

    if psa_id:
        shops = shops.filter(psa_id=psa_id)
    if status:
        shops = shops.filter(status=status)
    if assigned_user_id:
        shops = shops.filter(shop_profiles__user_id=assigned_user_id)
    if created_from:
        shops = shops.filter(created_at__date__gte=created_from)
    if created_to:
        shops = shops.filter(created_at__date__lte=created_to)
    if updated_from:
        shops = shops.filter(updated_at__date__gte=updated_from)
    if updated_to:
        shops = shops.filter(updated_at__date__lte=updated_to)

    paginator = Paginator(shops, int(per_page) if per_page in {'10', '25', '50', '100'} else 25)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    context = {
        'page_title': 'Shop Management',
        'page_subtitle': 'Create, review, and manage shops',
        'page_obj': page_obj,
        'shops': page_obj.object_list,
        'query': query,
        'psas': PSA.objects.order_by('name'),
        'users': User.objects.filter(is_active=True).order_by('username'),
        'selected_psa': psa_id,
        'selected_status': status,
        'selected_user': assigned_user_id,
        'selected_created_from': created_from,
        'selected_created_to': created_to,
        'selected_updated_from': updated_from,
        'selected_updated_to': updated_to,
        'selected_per_page': per_page,
        'current_query_string': request.GET.urlencode(),
    }
    return render(request, 'shop_list.html', context)


@login_required(login_url='login')
def shop_detail(request, pk):
    """Shop detail with metrics, assigned user, and recent activity."""
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role == 'Admin')):
        raise PermissionDenied("You do not have permission to access shop management.")

    shop = get_object_or_404(Shop, pk=pk)
    subshops = shop.subshops.all()
    employees = shop.employees.select_related('subshop', 'shop').all()
    recent_activity = SystemAuditLog.objects.filter(shop=shop).order_by('-timestamp')[:8]
    latest_upload = UploadBatch.objects.filter(created_by__profile__assigned_shops=shop).order_by('-created_at').first()
    training_upload_count = UploadBatch.objects.filter(created_by__profile__assigned_shops=shop, training_records__isnull=False).distinct().count()
    attendance_upload_count = UploadBatch.objects.filter(created_by__profile__assigned_shops=shop, attendance_records__isnull=False).distinct().count()

    context = {
        'page_title': shop.name,
        'page_subtitle': 'Shop Details & Dashboard',
        'shop': shop,
        'subshops': subshops,
        'employees': employees,
        'employee_count': employees.count(),
        'subshop_count': subshops.count(),
        'assigned_users': shop.assigned_users,
        'latest_upload': latest_upload,
        'training_upload_count': training_upload_count,
        'attendance_upload_count': attendance_upload_count,
        'recent_activity': recent_activity,
    }
    return render(request, 'shop_detail.html', context)


@login_required(login_url='login')
def shop_create(request):
    """Create new shop."""
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role == 'Admin')):
        raise PermissionDenied("You do not have permission to perform this action.")

    if request.method == 'POST':
        form = ShopForm(request.POST)
        if form.is_valid():
            shop = form.save(commit=False)
            shop.created_by = request.user
            shop.updated_by = request.user
            shop.save()
            form.sync_assigned_user(shop)
            Notification.objects.create(
                user=request.user,
                title='Shop Created',
                message=f"Shop '{shop.name}' was created successfully.",
                link=reverse('shop_detail', args=[shop.pk]),
                notification_type='Shop Management',
            )
            SystemAuditLog.objects.create(
                user=request.user,
                username_str=request.user.get_full_name() or request.user.username,
                role='Admin',
                shop=shop,
                shop_str=shop.name,
                module='Shop Management',
                action='SHOP_CREATED',
                description=f"Created shop '{shop.name}'.",
                ip_address=request.META.get('REMOTE_ADDR'),
            )
            messages.success(request, 'Shop created successfully.')
            return redirect('shop_list')
    else:
        form = ShopForm()

    context = {
        'page_title': 'Create Shop',
        'page_subtitle': 'Add New Shop',
        'form': form,
    }
    return render(request, 'shop_form.html', context)


@login_required(login_url='login')
def shop_edit(request, pk):
    """Edit existing shop."""
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role == 'Admin')):
        raise PermissionDenied("You do not have permission to perform this action.")

    shop = get_object_or_404(Shop, pk=pk)
    old_status = shop.status
    old_is_active = shop.is_active
    old_psa = shop.psa
    old_assigned_user = shop.assigned_users.first()

    if request.method == 'POST':
        form = ShopForm(request.POST, instance=shop)
        if form.is_valid():
            updated_shop = form.save(commit=False)
            updated_shop.updated_by = request.user
            updated_shop.save()
            form.sync_assigned_user(updated_shop)

            if old_status != updated_shop.status or old_is_active != updated_shop.is_active:
                action = 'SHOP_ACTIVATED' if updated_shop.is_active else 'SHOP_DEACTIVATED'
                SystemAuditLog.objects.create(
                    user=request.user,
                    username_str=request.user.get_full_name() or request.user.username,
                    role='Admin',
                    shop=updated_shop,
                    shop_str=updated_shop.name,
                    module='Shop Management',
                    action=action,
                    description=f"Set shop status to {updated_shop.status}.",
                    ip_address=request.META.get('REMOTE_ADDR'),
                )
            if old_psa != updated_shop.psa:
                SystemAuditLog.objects.create(
                    user=request.user,
                    username_str=request.user.get_full_name() or request.user.username,
                    role='Admin',
                    shop=updated_shop,
                    shop_str=updated_shop.name,
                    module='Shop Management',
                    action='SHOP_PSA_CHANGED',
                    description=f"Updated PSA from {old_psa} to {updated_shop.psa}.",
                    ip_address=request.META.get('REMOTE_ADDR'),
                )
            if old_assigned_user != updated_shop.assigned_users.first():
                SystemAuditLog.objects.create(
                    user=request.user,
                    username_str=request.user.get_full_name() or request.user.username,
                    role='Admin',
                    shop=updated_shop,
                    shop_str=updated_shop.name,
                    module='Shop Management',
                    action='SHOP_ASSIGNED_USER_CHANGED',
                    description='Updated assigned user.',
                    ip_address=request.META.get('REMOTE_ADDR'),
                )
            Notification.objects.create(
                user=request.user,
                title='Shop Updated',
                message=f"Shop '{updated_shop.name}' was updated successfully.",
                link=reverse('shop_detail', args=[updated_shop.pk]),
                notification_type='Shop Management',
            )
            SystemAuditLog.objects.create(
                user=request.user,
                username_str=request.user.get_full_name() or request.user.username,
                role='Admin',
                shop=updated_shop,
                shop_str=updated_shop.name,
                module='Shop Management',
                action='SHOP_EDITED',
                description=f"Updated shop '{updated_shop.name}'.",
                ip_address=request.META.get('REMOTE_ADDR'),
            )
            messages.success(request, 'Shop updated successfully.')
            return redirect('shop_detail', pk=updated_shop.pk)
    else:
        form = ShopForm(instance=shop)

    context = {
        'page_title': f'Edit {shop.name}',
        'page_subtitle': 'Edit Shop',
        'form': form,
        'shop': shop,
    }
    return render(request, 'shop_form.html', context)


@login_required(login_url='login')
def shop_activate(request, pk):
    """Activate an existing shop without deleting it."""
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role == 'Admin')):
        raise PermissionDenied("You do not have permission to perform this action.")

    shop = get_object_or_404(Shop, pk=pk)
    if request.method in ('GET', 'POST'):
        shop.status = 'Active'
        shop.is_active = True
        shop.updated_by = request.user
        shop.save(update_fields=['status', 'is_active', 'updated_by', 'updated_at'])
        Notification.objects.create(
            user=request.user,
            title='Shop Activated',
            message=f"Shop '{shop.name}' is now active.",
            link=reverse('shop_detail', args=[shop.pk]),
            notification_type='Shop Management',
        )
        SystemAuditLog.objects.create(
            user=request.user,
            username_str=request.user.get_full_name() or request.user.username,
            role='Admin',
            shop=shop,
            shop_str=shop.name,
            module='Shop Management',
            action='SHOP_ACTIVATED',
            description=f"Activated shop '{shop.name}'.",
            ip_address=request.META.get('REMOTE_ADDR'),
        )
        messages.success(request, 'Shop activated successfully.')
    return redirect('shop_detail', pk=shop.pk)


@login_required(login_url='login')
def shop_deactivate(request, pk):
    """Deactivate an existing shop without deleting it."""
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role == 'Admin')):
        raise PermissionDenied("You do not have permission to perform this action.")

    shop = get_object_or_404(Shop, pk=pk)
    if request.method in ('GET', 'POST'):
        shop.status = 'Inactive'
        shop.is_active = False
        shop.updated_by = request.user
        shop.save(update_fields=['status', 'is_active', 'updated_by', 'updated_at'])
        Notification.objects.create(
            user=request.user,
            title='Shop Deactivated',
            message=f"Shop '{shop.name}' is now inactive.",
            link=reverse('shop_detail', args=[shop.pk]),
            notification_type='Shop Management',
        )
        SystemAuditLog.objects.create(
            user=request.user,
            username_str=request.user.get_full_name() or request.user.username,
            role='Admin',
            shop=shop,
            shop_str=shop.name,
            module='Shop Management',
            action='SHOP_DEACTIVATED',
            description=f"Deactivated shop '{shop.name}'.",
            ip_address=request.META.get('REMOTE_ADDR'),
        )
        messages.success(request, 'Shop deactivated successfully.')
    return redirect('shop_detail', pk=shop.pk)


@login_required(login_url='login')
def shop_delete(request, pk):
    """Keep deletion disabled; this endpoint now deactivates the shop instead of removing it."""
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role == 'Admin')):
        raise PermissionDenied("You do not have permission to perform this action.")

    shop = get_object_or_404(Shop, pk=pk)
    if request.method == 'POST':
        shop.delete()
        messages.success(request, 'Shop deleted successfully.')
        return redirect('shop_list')

    context = {
        'page_title': f'Deactivate {shop.name}',
        'page_subtitle': 'Confirm Deactivation',
        'shop': shop,
    }
    return render(request, 'shop_confirm_delete.html', context)


@login_required(login_url='login')
def shop_user_assignment(request):
    """Admin view for assigning, reassigning, and removing users from shops."""
    if not is_admin_or_hr(request.user):
        raise PermissionDenied("You do not have permission to manage shop assignments.")

    if request.method == 'POST':
        action = (request.POST.get('action') or '').strip()
        user_id = request.POST.get('user')
        shop_id = request.POST.get('shop')

        if not user_id:
            messages.error(request, 'Please select a user to continue.')
            return redirect('shop_user_assignment')

        user = get_object_or_404(User, pk=user_id)
        profile = getattr(user, 'profile', None)

        if action == 'remove':
            if profile is not None:
                current_shops = list(profile.assigned_shops.all())
                for assigned_shop in current_shops:
                    profile.assigned_shops.remove(assigned_shop)
            Notification.objects.create(
                user=user,
                title='Shop Assignment Removed',
                message='Your shop assignment has been removed by the administrator.',
                link=reverse('user_dashboard'),
                notification_type='Shop Management',
            )
            SystemAuditLog.objects.create(
                user=request.user,
                username_str=request.user.get_full_name() or request.user.username,
                role='Admin',
                module='Shop User Assignment',
                action='SHOP_USER_REMOVED',
                description=f"Removed shop assignment for user '{user.username}'.",
                ip_address=request.META.get('REMOTE_ADDR'),
            )
            messages.success(request, 'Shop assignment removed successfully.')
            return redirect('shop_user_assignment')

        if not shop_id:
            messages.error(request, 'Please select a shop to continue.')
            return redirect('shop_user_assignment')

        shop = get_object_or_404(Shop, pk=shop_id)

        if profile is None:
            messages.error(request, 'Selected user profile could not be found.')
            return redirect('shop_user_assignment')
        if profile.role != 'User':
            messages.error(request, 'Only standard users can be assigned to shops.')
            return redirect('shop_user_assignment')
        if not user.is_active:
            messages.error(request, 'Selected user account is inactive.')
            return redirect('shop_user_assignment')
        if not shop.is_active or shop.status != 'Active':
            messages.error(request, 'Selected shop is not active and cannot receive assignments.')
            return redirect('shop_user_assignment')

        already_assigned = profile.assigned_shops.filter(pk=shop.pk).exists()
        if action == 'assign' and already_assigned:
            messages.info(request, 'This user is already assigned to the selected shop.')
            return redirect('shop_user_assignment')

        previous_shops = list(profile.assigned_shops.all())
        profile.assigned_shops.clear()
        profile.assigned_shops.add(shop)

        action_label = 'SHOP_USER_ASSIGNED' if action == 'assign' else 'SHOP_USER_REASSIGNED'
        description = f"Assigned user '{user.username}' to shop '{shop.name}'."
        if action == 'reassign' and previous_shops:
            description = f"Reassigned user '{user.username}' from {', '.join(s.name for s in previous_shops)} to shop '{shop.name}'."

        Notification.objects.create(
            user=user,
            title='Shop Assignment',
            message=f"You have been assigned to {shop.name}.",
            link=reverse('user_dashboard'),
            notification_type='Shop Management',
        )
        SystemAuditLog.objects.create(
            user=request.user,
            username_str=request.user.get_full_name() or request.user.username,
            role='Admin',
            shop=shop,
            shop_str=shop.name,
            module='Shop User Assignment',
            action=action_label,
            description=description,
            ip_address=request.META.get('REMOTE_ADDR'),
        )

        try:
            recipient = user.email or user.username
            send_mail(
                subject='Shop Assignment - Tata TNI System',
                message=(
                    f"Hello {user.get_full_name() or user.username},\n\n"
                    f"You have been assigned to {shop.name}.\n"
                    f"You may now log in to the Tata TNI System using your registered username '{user.username}'.\n\n"
                    f"Login URL: {request.build_absolute_uri(reverse('login'))}\n\n"
                    "Regards,\nTata Motors HR"
                ),
                from_email=None,
                recipient_list=[recipient],
                fail_silently=False,
            )
            SystemAuditLog.objects.create(
                user=request.user,
                username_str=request.user.get_full_name() or request.user.username,
                role='Admin',
                shop=shop,
                shop_str=shop.name,
                module='Shop User Assignment',
                action='SHOP_USER_ASSIGNMENT_EMAIL_SENT',
                description=f"Prepared and sent assignment email to '{user.username}'.",
                ip_address=request.META.get('REMOTE_ADDR'),
            )
        except Exception as exc:
            SystemAuditLog.objects.create(
                user=request.user,
                username_str=request.user.get_full_name() or request.user.username,
                role='Admin',
                shop=shop,
                shop_str=shop.name,
                module='Shop User Assignment',
                action='SHOP_USER_ASSIGNMENT_EMAIL_FAILED',
                description=f"Assignment email could not be sent: {exc}",
                ip_address=request.META.get('REMOTE_ADDR'),
            )

        messages.success(request, 'Shop assignment updated successfully.')
        return redirect('shop_user_assignment')

    query = request.GET.get('q', '').strip()
    shop_id = request.GET.get('shop', '')
    user_id = request.GET.get('user', '')
    status_filter = request.GET.get('status', '')
    per_page = request.GET.get('per_page', '25')

    users = User.objects.select_related('profile').order_by('username')
    if query:
        users = users.filter(
            Q(username__icontains=query) |
            Q(first_name__icontains=query) |
            Q(last_name__icontains=query) |
            Q(email__icontains=query)
        )

    assignment_rows = []
    for user in users:
        profile = getattr(user, 'profile', None)
        assigned_shop = None
        if profile is not None:
            assigned_shop = profile.assigned_shops.filter(is_active=True).order_by('name').first()
        if status_filter:
            status = 'Inactive' if not user.is_active else ('Assigned' if assigned_shop else 'Not Assigned')
            if status != status_filter:
                continue
        if shop_id and (assigned_shop is None or str(assigned_shop.pk) != str(shop_id)):
            continue
        if user_id and str(user.pk) != str(user_id):
            continue
        assignment_rows.append({
            'user': user,
            'profile': profile,
            'assigned_shop': assigned_shop,
            'status': 'Inactive' if not user.is_active else ('Assigned' if assigned_shop else 'Not Assigned'),
        })

    paginator = Paginator(assignment_rows, int(per_page) if per_page in {'10', '25', '50', '100'} else 25)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    history_logs = SystemAuditLog.objects.filter(module='Shop User Assignment').order_by('-timestamp')[:20]

    context = {
        'page_title': 'Shop User Assignment',
        'page_subtitle': 'Assign, reassign, remove, and review shop-user relationships',
        'page_obj': page_obj,
        'assignment_rows': page_obj.object_list,
        'shops': Shop.objects.filter(is_active=True).order_by('name'),
        'users': User.objects.filter(is_active=True).order_by('username'),
        'query': query,
        'selected_shop': shop_id,
        'selected_user': user_id,
        'selected_status': status_filter,
        'selected_per_page': per_page,
        'history_logs': history_logs,
        'current_query_string': request.GET.urlencode(),
    }
    return render(request, 'shop_user_assignment.html', context)





@login_required(login_url='login')
def upload_approve_reject(request, batch_id, action):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role in ('Admin', 'HR', 'HR Admin'))):
        raise PermissionDenied("You do not have permission to approve uploads.")
        
    batch = get_object_or_404(UploadBatch, pk=batch_id)
    
    if request.method == 'POST':
        if action == 'approve':
            try:
                uploaded_file_obj = batch.uploaded_files.first()
                if not uploaded_file_obj:
                    raise ValueError("No file attached to this batch.")
                    
                if batch.upload_type == 'Attendance':
                    from dashboard.services import process_attendance_upload_batch
                    process_attendance_upload_batch(batch, uploaded_file_obj)
                else:
                    from dashboard.services import apply_upload
                    allowed_shops = get_user_shops(batch.created_by)
                    result = apply_upload(uploaded_file_obj.file.path, batch, allowed_shops=allowed_shops)
                    if result.get('errors') and result.get('processed') == 0:
                        raise ValueError(result['errors'][0])
                        
                batch.approval_status = 'Approved'
                batch.status = UploadBatch.STATUS_COMPLETED
                batch.save(update_fields=['approval_status', 'status'])
                messages.success(request, f"Upload '{batch.title}' has been approved and processed successfully.")
                
            except Exception as e:
                batch.status = UploadBatch.STATUS_FAILED
                batch.remarks = str(e)
                batch.save(update_fields=['status', 'remarks'])
                messages.error(request, f"Failed to process upload during approval: {str(e)}")
                
        elif action == 'reject':
            rejection_reason = request.POST.get('rejection_reason', '')
            batch.approval_status = 'Rejected'
            batch.status = UploadBatch.STATUS_FAILED
            batch.rejection_reason = rejection_reason
            batch.save(update_fields=['approval_status', 'status', 'rejection_reason'])
            messages.success(request, f"Upload '{batch.title}' has been rejected.")
            
    return redirect('upload_history')
