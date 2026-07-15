import json
import pandas as pd
from datetime import datetime, date
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q, Count, Sum, Avg
from django.http import HttpResponse, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.core.mail import send_mail

from django.contrib.auth.models import User
from users.models import UserProfile, EmailTemplate, SecurityAlertLog
from dashboard.models import (
    Department, Shop, SubShop, CostCenter, PSA, FIC, Employee,
    TrainingProgram, EmployeeTraining, Attendance, UploadBatch, SystemAuditLog, Notification, Report
)
from dashboard.views import is_shop_head, is_admin_or_hr, get_user_shops, get_filtered_employees, _get_user_notifications
from dashboard.services import log_upload_change, sync_workbook_changes, regenerate_all_reports
from dashboard.analytics import create_analytics_snapshot

def shop_head_required(view_func):
    @login_required(login_url='login')
    def _wrapped_view(request, *args, **kwargs):
        if not is_shop_head(request.user) and not is_admin_or_hr(request.user):
            return render(request, '403.html', status=403)
        return view_func(request, *args, **kwargs)
    return _wrapped_view


def log_shophead_action(request, module, action, description, shop=None, upload_batch=None):
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    ip = x_forwarded_for.split(',')[0] if x_forwarded_for else request.META.get('REMOTE_ADDR')
    
    role = 'Shop Head'
    if hasattr(request.user, 'profile'):
        role = request.user.profile.role
        
    return SystemAuditLog.objects.create(
        user=request.user,
        username_str=request.user.username,
        role=role,
        shop=shop,
        module=module,
        action=action,
        description=description,
        ip_address=ip,
        upload_batch=upload_batch
    )



@shop_head_required
def shophead_dashboard(request):
    allowed_shops = get_user_shops(request.user)
    assigned_psa = getattr(request.user.profile, 'assigned_psa', None)
    
    # Base querysets
    employees_qs = Employee.objects.filter(shop__in=allowed_shops)
    if assigned_psa:
        employees_qs = employees_qs.filter(psa=assigned_psa)

    assignments_qs = EmployeeTraining.objects.filter(employee__shop__in=allowed_shops)
    if assigned_psa:
        assignments_qs = assignments_qs.filter(employee__psa=assigned_psa)

    # 1. Read filter inputs
    selected_training = request.GET.get('training', '')
    selected_status = request.GET.get('status', '')
    selected_from_year = request.GET.get('from_year', '')
    selected_to_year = request.GET.get('to_year', '')

    # 2. Apply filters
    if selected_training:
        assignments_qs = assignments_qs.filter(training_id=int(selected_training))
        employees_qs = employees_qs.filter(training_records__training_id=int(selected_training))
    if selected_status:
        assignments_qs = assignments_qs.filter(status=selected_status)
    if selected_from_year and selected_from_year.isdigit():
        from_year = int(selected_from_year)
        from_date = date(from_year, 4, 1)
        assignments_qs = assignments_qs.filter(
            Q(due_date__gte=from_date) | Q(completion_date__gte=from_date) | Q(upload_batch__upload_year__gte=from_year)
        )
    if selected_to_year and selected_to_year.isdigit():
        to_year = int(selected_to_year)
        to_date = date(to_year + 1, 3, 31)
        assignments_qs = assignments_qs.filter(
            Q(due_date__lte=to_date) | Q(completion_date__lte=to_date) | Q(upload_batch__upload_year__lte=to_year)
        )

    # 3. Calculate KPIs dynamically from the filtered assignments
    total_employees = assignments_qs.values_list('employee_id', flat=True).distinct().count()
    if not any([selected_training, selected_status, selected_from_year, selected_to_year]):
        total_employees = employees_qs.count()

    total_training_programs = assignments_qs.values_list('training_id', flat=True).distinct().count()
    if not any([selected_training, selected_status, selected_from_year, selected_to_year]):
        trainings_count_qs = TrainingProgram.objects.filter(employee_trainings__employee__shop__in=allowed_shops)
        if assigned_psa:
            trainings_count_qs = trainings_count_qs.filter(employee_trainings__employee__psa=assigned_psa)
        total_training_programs = trainings_count_qs.distinct().count()

    total_training_assignments = assignments_qs.count()
    completed_trainings = assignments_qs.filter(status='Completed').count()
    pending_trainings = assignments_qs.filter(status='Pending').count()
    not_assigned_trainings = assignments_qs.filter(status='Not Assigned').count()

    compliance_percentage = round((completed_trainings / total_training_assignments * 100), 1) if total_training_assignments > 0 else 0.0

    status_pie_labels = json.dumps(['Completed', 'Pending', 'Not Assigned'])
    status_pie_values = json.dumps([completed_trainings, pending_trainings, not_assigned_trainings])

    # Dynamic choices for Training dropdown
    trainings = TrainingProgram.objects.filter(employee_trainings__employee__shop__in=allowed_shops)
    if assigned_psa:
        trainings = trainings.filter(employee_trainings__employee__psa=assigned_psa)
    trainings = trainings.distinct().order_by('name')

    # Year choices from analytics
    from .analytics import get_financial_year_filter_options
    _, available_years = get_financial_year_filter_options()

    # Assigned PSA names
    if assigned_psa:
        assigned_psa_names = assigned_psa.name
    else:
        assigned_psas = PSA.objects.filter(employee__shop__in=allowed_shops).distinct().order_by('name')
        assigned_psa_names = ', '.join([p.name for p in assigned_psas]) if assigned_psas.exists() else 'N/A'

    # Training year
    training_year = date.today().year

    context = {
        'page_title': 'Shop Head Dashboard',
        'page_subtitle': f"Assigned Shops: {', '.join([s.name for s in allowed_shops]) if allowed_shops else 'None'}",
        'total_employees': total_employees,
        'total_training_programs': total_training_programs,
        'total_training_assignments': total_training_assignments,
        'completed_trainings': completed_trainings,
        'pending_trainings': pending_trainings,
        'not_assigned_trainings': not_assigned_trainings,
        'compliance_percentage': compliance_percentage,
        'status_pie_labels': status_pie_labels,
        'status_pie_values': status_pie_values,
        'assigned_psa_names': assigned_psa_names,
        'training_year': training_year,
        'trainings': trainings,
        'available_years': available_years,
        'selected_training': selected_training,
        'selected_status': selected_status,
        'selected_from_year': selected_from_year,
        'selected_to_year': selected_to_year,
    }
    return render(request, 'shophead_dashboard.html', context)


@shop_head_required
def shophead_employee_list(request):
    allowed_shops = get_user_shops(request.user)
    employees = get_filtered_employees(request, allowed_shops)

    paginator = Paginator(employees, 50)
    page = request.GET.get('page', 1)
    page_obj = paginator.get_page(page)
    custom_page_range = paginator.get_elided_page_range(page_obj.number, on_each_side=2, on_ends=1)

    upload_batches = UploadBatch.objects.filter(Q(training_records__employee__shop__in=allowed_shops) | Q(attendance_records__employee__shop__in=allowed_shops)).distinct().order_by('-created_at')
    upload_years = UploadBatch.objects.filter(Q(training_records__employee__shop__in=allowed_shops) | Q(attendance_records__employee__shop__in=allowed_shops)).exclude(upload_year__isnull=True).values_list('upload_year', flat=True).distinct().order_by('-upload_year')

    employee_choices = Employee.objects.filter(shop__in=allowed_shops).order_by('name').values('pk', 'name', 'employee_id')

    from dashboard.analytics import get_financial_year_filter_options
    _, available_years = get_financial_year_filter_options()

    context = {
        'page_title': 'Employees',
        'page_subtitle': 'Manage Shop Employees',
        'page_obj': page_obj,
        'custom_page_range': custom_page_range,
        'employees': page_obj.object_list,
        'query': request.GET.get('q', '').strip(),
        'upload_batches': upload_batches,
        'upload_years': upload_years,
        'available_years': available_years,
        'selected_training_status': request.GET.get('training_status', ''),
        'selected_attendance_status': request.GET.get('attendance_status', ''),
        'selected_employee': request.GET.get('employee', ''),
        'selected_from_year': request.GET.get('from_year', ''),
        'selected_to_year': request.GET.get('to_year', ''),
        'selected_upload_batch': request.GET.get('upload_batch', ''),
        'selected_upload_year': request.GET.get('upload_year', ''),
        'query_params': request.GET.urlencode(),
    }
    return render(request, 'shophead_employee_list.html', context)


from dashboard.forms import EmployeeForm, EmployeeTrainingFormSet


@shop_head_required
def shophead_employee_detail(request, pk):
    employee = get_object_or_404(Employee, pk=pk)
    allowed_shops = get_user_shops(request.user)
    if employee.shop not in allowed_shops:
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

@shop_head_required
def shophead_employee_create(request):
    employee = Employee()
    allowed_shops = get_user_shops(request.user)
    if request.method == 'POST':
        form = EmployeeForm(request.POST)
        form.fields['shop'].queryset = allowed_shops
        formset = EmployeeTrainingFormSet(request.POST, instance=employee)
        if form.is_valid() and formset.is_valid():
            employee = form.save()
            formset.instance = employee
            formset.save()
            
            # Log audit
            log_shophead_action(
                request,
                module="Employee Management",
                action="EMPLOYEE_CREATE",
                description=f"Created employee {employee.name} ({employee.t_number}) for Shop {employee.shop.name}",
                shop=employee.shop
            )
            
            # Sync reports
            regenerate_all_reports()
            
            messages.success(request, 'Employee created successfully.')
            return redirect('shophead_employee_list')
    else:
        form = EmployeeForm()
        form.fields['shop'].queryset = allowed_shops
        formset = EmployeeTrainingFormSet(instance=employee)
        
    context = {
        'page_title': 'Create Employee',
        'page_subtitle': 'Add New Employee',
        'form': form,
        'formset': formset,
    }
    return render(request, 'shophead_employee_form.html', context)


@shop_head_required
def shophead_employee_edit(request, pk):
    allowed_shops = get_user_shops(request.user)
    employee = get_object_or_404(Employee, pk=pk, shop__in=allowed_shops)
    if request.method == 'POST':
        form = EmployeeForm(request.POST, instance=employee)
        form.fields['shop'].queryset = allowed_shops
        formset = EmployeeTrainingFormSet(request.POST, instance=employee)
        if form.is_valid() and formset.is_valid():
            employee = form.save()
            formset.instance = employee
            formset.save()
            
            # Log audit
            log_shophead_action(
                request,
                module="Employee Management",
                action="EMPLOYEE_EDIT",
                description=f"Edited employee {employee.name} ({employee.t_number})",
                shop=employee.shop
            )
            
            # Sync all affected workbooks and update snapshots
            related_batches = list(UploadBatch.objects.filter(training_records__employee=employee).distinct())
            for batch in related_batches:
                create_analytics_snapshot(batch)
                for uploaded_file in batch.uploaded_files.all():
                    sync_workbook_changes(batch, uploaded_file)
            regenerate_all_reports()
            
            messages.success(request, 'Employee updated successfully.')
            return redirect('shophead_employee_list')
    else:
        form = EmployeeForm(instance=employee)
        form.fields['shop'].queryset = allowed_shops
        formset = EmployeeTrainingFormSet(instance=employee)
        
    context = {
        'page_title': 'Edit Employee',
        'page_subtitle': f"Modify {employee.name}",
        'form': form,
        'formset': formset,
    }
    return render(request, 'shophead_employee_form.html', context)


@shop_head_required
def shophead_employee_delete(request, pk):
    allowed_shops = get_user_shops(request.user)
    employee = get_object_or_404(Employee, pk=pk, shop__in=allowed_shops)
    if request.method == 'POST':
        name = employee.name
        t_number = employee.t_number
        shop = employee.shop
        
        # Find related batches before deletion
        related_batches = list(UploadBatch.objects.filter(training_records__employee=employee).distinct())
        
        employee.delete()
        
        # Sync all affected workbooks and update snapshots
        for batch in related_batches:
            create_analytics_snapshot(batch)
            for uploaded_file in batch.uploaded_files.all():
                sync_workbook_changes(batch, uploaded_file)
        regenerate_all_reports()
        
        # Log audit
        log_shophead_action(
            request,
            module="Employee Management",
            action="EMPLOYEE_DELETE",
            description=f"Deleted employee {name} ({t_number})",
            shop=shop
        )
        
        messages.success(request, 'Employee deleted successfully.')
        return redirect('shophead_employee_list')
    return render(request, 'employee_confirm_delete.html', {'employee': employee})


import csv

@shop_head_required
def shophead_employee_export(request):
    allowed_shops = get_user_shops(request.user)
    employees = get_filtered_employees(request, allowed_shops)
    
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="employees_export_{datetime.now().strftime("%Y%m%d_%H%M%S")}.csv"'
    
    writer = csv.writer(response)
    writer.writerow([
        'Employee ID', 'T Number', 'Name', 'Email', 'Phone Number', 'Shop', 'SubShop', 
        'Department', 'Cost Center', 'Grade Band', 'PSA', 'FIC', 'Designation', 
        'Employment Status', 'Training Status', 'Attendance Status', 'Date Joined'
    ])
    
    for emp in employees:
        writer.writerow([
            emp.employee_id or '',
            emp.t_number or '',
            emp.name,
            emp.email or '',
            emp.mobile_number,
            emp.shop.name if emp.shop else '',
            emp.subshop.name if emp.subshop else '',
            emp.department.name if emp.department else '',
            emp.cost_center.code if emp.cost_center else '',
            emp.grade_band,
            emp.psa.name if emp.psa else '',
            emp.fic.name if emp.fic else '',
            emp.designation,
            emp.employment_status,
            emp.training_status,
            emp.attendance_status,
            emp.date_joined
        ])
    
    # Log audit
    log_shophead_action(
        request,
        module="Employee Management",
        action="EMPLOYEE_EXPORT",
        description="Exported employees list as CSV"
    )
    
    return response


@shop_head_required
def shophead_attendance_list(request):
    allowed_shops = get_user_shops(request.user)
    
    # Filters
    query = request.GET.get('q', '').strip()
    selected_shop = request.GET.get('shop', '')
    selected_status = request.GET.get('status', '')
    selected_training = request.GET.get('training', '')
    
    attendance_qs = Attendance.objects.filter(employee__shop__in=allowed_shops).select_related('employee', 'employee__shop', 'training', 'upload_batch')
    
    if query:
        attendance_qs = attendance_qs.filter(
            Q(employee__name__icontains=query) |
            Q(employee__t_number__icontains=query) |
            Q(trainer_name__icontains=query)
        )
        
    if selected_shop:
        attendance_qs = attendance_qs.filter(employee__shop_id=selected_shop)
        
    if selected_status:
        attendance_qs = attendance_qs.filter(attendance_status=selected_status)
        
    if selected_training:
        attendance_qs = attendance_qs.filter(training_id=selected_training)
        
    # Pagination for attendance records
    paginator = Paginator(attendance_qs.order_by('-training_date', '-id'), 50)
    page = request.GET.get('page', 1)
    page_obj = paginator.get_page(page)
    custom_page_range = paginator.get_elided_page_range(page_obj.number, on_each_side=2, on_ends=1)
    
    # Upload batches created by this user
    upload_batches = UploadBatch.objects.filter(created_by=request.user).order_by('-created_at')
    
    # Dropdowns context
    trainings = TrainingProgram.objects.all().order_by('name')
    
    context = {
        'page_title': 'Attendance & Uploads',
        'page_subtitle': 'Manage Shop Attendance',
        'page_obj': page_obj,
        'custom_page_range': custom_page_range,
        'attendance_records': page_obj.object_list,
        'upload_batches': upload_batches,
        'shops': allowed_shops,
        'trainings': trainings,
        'query': query,
        'selected_shop': selected_shop,
        'selected_status': selected_status,
        'selected_training': selected_training,
    }
    return render(request, 'shophead_attendance_list.html', context)


from dashboard.forms import AttendanceUploadForm, AttendanceForm
from dashboard.views import normalize_attendance_status
from dashboard.models import UploadedFile

@shop_head_required
def shophead_attendance_upload(request):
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

                allowed_shops = get_user_shops(request.user)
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
                    return render(request, 'shophead_attendance_upload.html', {'form': form})

                # Create Pending Batch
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

                Notification.objects.create(
                    sender=request.user,
                    user=request.user,
                    title='Attendance Upload Submitted',
                    message=f"Your attendance upload '{batch.title}' is pending approval.",
                    link=reverse('shophead_attendance_list'),
                    notification_type=Notification.NotificationType.INFORMATION,
                    priority=Notification.Priority.MEDIUM,
                )
                Notification.objects.create(
                    sender=request.user,
                    user=None,
                    title='New Attendance Upload Pending Approval',
                    message=f"A new attendance upload batch '{batch.title}' by {request.user.get_full_name() or request.user.username} is pending approval.",
                    link=reverse('upload_history'),
                    notification_type=Notification.NotificationType.INFORMATION,
                    priority=Notification.Priority.MEDIUM,
                )

                messages.success(request, 'Attendance file uploaded successfully. It is now pending approval by the HR Admin.')
                return redirect('shophead_attendance_list')
            except Exception as exc:
                messages.error(request, str(exc))
                return render(request, 'shophead_attendance_upload.html', {'form': form})
    else:
        form = AttendanceUploadForm()
    return render(request, 'shophead_attendance_upload.html', {'form': form})

@shop_head_required
def shophead_attendance_edit(request, pk):
    allowed_shops = get_user_shops(request.user)
    attendance = get_object_or_404(Attendance, pk=pk, employee__shop__in=allowed_shops)
    if request.method == 'POST':
        form = AttendanceForm(request.POST, instance=attendance)
        form.fields['employee'].queryset = Employee.objects.filter(shop__in=allowed_shops)
        if form.is_valid():
            attendance = form.save()
            # Log audit
            log_shophead_action(
                request,
                module="Attendance Management",
                action="ATTENDANCE_EDIT",
                description=f"Edited attendance for {attendance.employee.name} - {attendance.training.name}",
                shop=attendance.employee.shop
            )
            messages.success(request, 'Attendance record updated successfully.')
            return redirect('shophead_attendance_list')
    else:
        form = AttendanceForm(instance=attendance)
        form.fields['employee'].queryset = Employee.objects.filter(shop__in=allowed_shops)
        
    return render(request, 'shophead_attendance_edit.html', {'form': form, 'attendance': attendance})


@shop_head_required
def shophead_attendance_delete(request, pk):
    allowed_shops = get_user_shops(request.user)
    attendance = get_object_or_404(Attendance, pk=pk, employee__shop__in=allowed_shops)
    if request.method == 'POST':
        emp_name = attendance.employee.name
        t_name = attendance.training.name
        
        if attendance.approval_status == 'Approved' and attendance.attendance_status == 'Completed':
            et = EmployeeTraining.objects.filter(employee=attendance.employee, training=attendance.training).first()
            if et:
                et.status = 'Pending'
                et.completion_percentage = 0.0
                et.save()
                
        attendance.delete()
        
        # Log audit
        log_shophead_action(
            request,
            module="Attendance Management",
            action="ATTENDANCE_DELETE",
            description=f"Deleted attendance record for {emp_name} - {t_name}",
            shop=attendance.employee.shop
        )
        
        messages.success(request, "Attendance record deleted successfully.")
    return redirect('shophead_attendance_list')


@shop_head_required
def shophead_attendance_delete_batch(request, batch_id):
    batch = get_object_or_404(UploadBatch, pk=batch_id, created_by=request.user)
    if batch.approval_status == 'Approved':
        messages.error(request, "Approved batches cannot be deleted.")
        return redirect('shophead_attendance_list')
        
    name = batch.title
    batch.attendance_records.all().delete()
    batch.delete()
    
    # Log audit
    log_shophead_action(
        request,
        module="Attendance Management",
        action="ATTENDANCE_BATCH_DELETE",
        description=f"Deleted attendance batch '{name}' and its records",
        upload_batch=batch
    )
    
    messages.success(request, f"Attendance batch '{name}' and its records deleted successfully.")
    return redirect('shophead_attendance_list')


from django.urls import reverse

@shop_head_required
def shophead_report_list(request):
    reports = Report.objects.filter(generated_by=request.user).select_related('generated_by')
    
    paginator = Paginator(reports, 25)
    page = request.GET.get('page', 1)
    page_obj = paginator.get_page(page)
    
    allowed_shops = get_user_shops(request.user)
    has_uploaded_data = EmployeeTraining.objects.filter(upload_batch__isnull=False, employee__shop__in=allowed_shops).exists()
    
    batches = UploadBatch.objects.filter(training_records__employee__shop__in=allowed_shops).distinct().order_by('-created_at')
    upload_years = sorted(
        set(
            UploadBatch.objects.filter(upload_year__isnull=False, training_records__employee__shop__in=allowed_shops).values_list('upload_year', flat=True)
        ),
        reverse=True,
    )
    trainings = TrainingProgram.objects.filter(employee_trainings__employee__shop__in=allowed_shops, employee_trainings__upload_batch__isnull=False, is_active=True).distinct().order_by('name')
    psas = PSA.objects.filter(employee__shop__in=allowed_shops, employee__training_records__upload_batch__isnull=False).distinct().order_by('name')
    grades = list(
        Employee.objects.filter(shop__in=allowed_shops, training_records__upload_batch__isnull=False)
        .exclude(grade_band__isnull=True)
        .exclude(grade_band='')
        .values_list('grade_band', flat=True)
        .distinct()
        .order_by('grade_band')
    )
    employees = Employee.objects.filter(shop__in=allowed_shops, training_records__upload_batch__isnull=False).distinct().order_by('name')
    status_choices = ['Completed', 'Pending', 'Not Assigned']
    
    from .analytics import get_financial_year_filter_options
    _, available_years = get_financial_year_filter_options()
    
    context = {
        'page_title': 'Reports',
        'page_subtitle': 'Shop-Scoped Generated Reports',
        'page_obj': page_obj,
        'reports': page_obj.object_list,
        'has_uploaded_data': has_uploaded_data,
        'available_years': available_years,
        'batches': batches,
        'upload_years': upload_years,
        'trainings': trainings,
        'psas': psas,
        'grades': grades,
        'employees': employees,
        'status_choices': status_choices,
        'selected_batch': request.GET.get('batch', ''),
        'selected_upload_year': request.GET.get('upload_year', ''),
        'selected_training': request.GET.get('training', ''),
        'selected_psa': request.GET.get('psa', ''),
        'selected_grade': request.GET.get('grade', ''),
        'selected_employee': request.GET.get('employee', ''),
        'selected_status': request.GET.get('status', ''),
    }
    return render(request, 'shophead_report_list.html', context)


@shop_head_required
def shophead_report_generate(request):
    from dashboard.services import generate_report_file, get_report_data
    
    allowed_shops = get_user_shops(request.user)
    has_uploaded_data = EmployeeTraining.objects.filter(upload_batch__isnull=False, employee__shop__in=allowed_shops).exists()
    if not has_uploaded_data:
        messages.error(request, "No data available. Please upload a TNI data batch first.")
        return redirect('shophead_report_list')
        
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
    }
    
    normalized_filters = {}
    for key in ('batch', 'training', 'psa', 'employee'):
        value = filters.get(key)
        if value and str(value).isdigit():
            normalized_filters[key] = int(value)
    if filters.get('upload_year') and str(filters['upload_year']).isdigit():
        normalized_filters['upload_year'] = int(filters['upload_year'])
    if filters.get('grade'):
        normalized_filters['grade'] = filters['grade']
    if filters.get('status'):
        normalized_filters['status'] = filters['status']
        
    normalized_filters['allowed_shops'] = allowed_shops
    
    try:
        filtered_data = get_report_data(**normalized_filters)
    except Exception as e:
        messages.error(request, f"Error preparing report filters: {str(e)}")
        return redirect(f"{reverse('shophead_report_list')}?{request.GET.urlencode()}")
        
    if filtered_data.get('total_employees', 0) == 0 and filtered_data.get('total_trainings', 0) == 0:
        messages.error(request, "No data available for the selected filters.")
        return redirect(f"{reverse('shophead_report_list')}?{request.GET.urlencode()}")
        
    try:
        report = Report.objects.create(
            report_type='Plant',
            export_format=db_format,
            title=f"TNI Scoped Report - {db_format}" + (" (Filtered)" if normalized_filters else ""),
            generated_by=request.user,
        )
        generate_report_file(report, filters=normalized_filters)
        
        # Log audit
        log_shophead_action(
            request,
            module="Reports",
            action="REPORT_GENERATE",
            description=f"Generated report '{report.title}' ({db_format})"
        )
        Notification.objects.create(
            sender=request.user,
            user=request.user,
            title='Report Generated',
            message=f"Your {db_format} report '{report.title}' was generated successfully.",
            link=reverse('shophead_report_list'),
            notification_type=Notification.NotificationType.INFORMATION,
            priority=Notification.Priority.MEDIUM,
        )
        
        messages.success(request, f"{db_format} Report generated successfully.")
    except Exception as e:
        messages.error(request, f"Error generating report: {str(e)}")
        
    return redirect(f"{reverse('shophead_report_list')}?{request.GET.urlencode()}")


@shop_head_required
def shophead_activity_log(request):
    logs = SystemAuditLog.objects.filter(user=request.user).order_by('-timestamp')
    query = request.GET.get('q', '').strip()
    if query:
        logs = logs.filter(
            Q(module__icontains=query) |
            Q(action__icontains=query) |
            Q(description__icontains=query)
        )
    paginator = Paginator(logs, 25)
    page = request.GET.get('page', 1)
    page_obj = paginator.get_page(page)
    
    context = {
        'page_title': 'My Activity Log',
        'page_subtitle': 'View your recent actions',
        'page_obj': page_obj,
        'logs': page_obj.object_list,
        'query': query,
    }
    return render(request, 'shophead_activity_log.html', context)


def _get_shophead_notifications_queryset(user):
    return _get_user_notifications(user)


@shop_head_required
def shophead_notification_list(request):
    qs = _get_shophead_notifications_queryset(request.user)
    query = request.GET.get('q', '').strip()
    if query:
        qs = qs.filter(Q(title__icontains=query) | Q(message__icontains=query))

    qs = qs.order_by('-created_at')
    paginator = Paginator(qs, 20)
    page = paginator.get_page(request.GET.get('page'))
    unread_count = qs.filter(is_read=False).count()

    return render(request, 'shophead_notification_list.html', {
        'notifications': page,
        'query': query,
        'unread_notifications_count': unread_count,
    })


@shop_head_required
@require_POST
def shophead_mark_all_notifications_read(request):
    qs = _get_shophead_notifications_queryset(request.user).filter(is_read=False)
    qs.update(is_read=True)
    messages.success(request, 'All notifications marked as read.')
    return redirect(request.POST.get('next') or reverse('shophead_notification_list'))


@shop_head_required
def shophead_read_notification(request, pk):
    notification = get_object_or_404(_get_shophead_notifications_queryset(request.user), pk=pk)
    notification.mark_as_read()
    next_url = request.GET.get('next') or reverse('shophead_notification_list')
    return redirect(next_url)


@shop_head_required
def shophead_tni_upload(request):
    from dashboard.forms import TNIUploadForm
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
            
            Notification.objects.create(
                sender=request.user,
                user=request.user,
                title='TNI Upload Submitted',
                message=f"Your TNI upload '{batch.title}' is pending approval.",
                link=reverse('shophead_tni_upload'),
                notification_type=Notification.NotificationType.TRAINING,
                priority=Notification.Priority.MEDIUM,
            )
            Notification.objects.create(
                sender=request.user,
                user=None,
                title='New TNI Upload Pending Approval',
                message=f"A new TNI upload batch '{batch.title}' by {request.user.get_full_name() or request.user.username} is pending approval.",
                link=reverse('upload_history'),
                notification_type=Notification.NotificationType.TRAINING,
                priority=Notification.Priority.MEDIUM,
            )
            
            messages.success(request, 'TNI file uploaded successfully. It is now pending approval by the HR Admin.')
            return redirect('shophead_attendance_list')
    else:
        form = TNIUploadForm()
    return render(request, 'shophead_tni_upload.html', {'form': form})
