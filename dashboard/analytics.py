from datetime import date
from typing import Optional

import pandas as pd
from django.db.models import Q

from .models import EmployeeTraining, TrainingProgram, UploadBatch, Employee, PSA, AnalyticsSnapshot, Attendance
from .services import detect_training_groups, detect_employee_columns, _read_upload_file
from .utils import build_status


def _normalize_status_value(status_value):
    if status_value is None:
        return 'Not Assigned'
    text = str(status_value).strip()
    if text == '' or text.lower() in ('nan', 'nat', 'none'):
        return 'Not Assigned'
    return build_status(text)


def _is_not_assigned_status(status_value):
    """Returns True only when the training status cell was blank/null/empty in the uploaded file."""
    normalized = _normalize_status_value(status_value)
    return normalized == 'Not Assigned'


def _resolve_financial_year_bounds(from_year=None, to_year=None):
    if from_year is None and to_year is None:
        return None, None

    start_year = int(from_year) if from_year is not None else 2000
    end_year = int(to_year) if to_year is not None else start_year
    start_date = date(start_year, 4, 1)
    end_date = date(end_year + 1, 3, 31)
    return start_date, end_date


def _apply_financial_year_filter(queryset, from_year=None, to_year=None):
    start_date, end_date = _resolve_financial_year_bounds(from_year, to_year)
    if start_date is None or end_date is None:
        return queryset

    date_filter = (
        Q(due_date__range=(start_date, end_date)) |
        Q(completion_date__range=(start_date, end_date)) |
        Q(created_at__date__range=(start_date, end_date)) |
        Q(updated_at__date__range=(start_date, end_date)) |
        Q(upload_batch__created_at__date__range=(start_date, end_date)) |
        Q(upload_batch__processed_at__date__range=(start_date, end_date))
    )
    batch_year_filter = Q()
    if from_year is not None:
        batch_year_filter &= Q(upload_batch__upload_year__gte=from_year)
    if to_year is not None:
        batch_year_filter &= Q(upload_batch__upload_year__lte=to_year)

    return queryset.filter(date_filter | batch_year_filter)


def get_financial_year_filter_options():
    years = set()

    for due_date in EmployeeTraining.objects.exclude(due_date__isnull=True).values_list('due_date', flat=True):
        if due_date is not None:
            years.add(due_date.year if due_date.month >= 4 else due_date.year - 1)

    for completion_date in EmployeeTraining.objects.exclude(completion_date__isnull=True).values_list('completion_date', flat=True):
        if completion_date is not None:
            years.add(completion_date.year if completion_date.month >= 4 else completion_date.year - 1)

    for training_date in Attendance.objects.exclude(training_date__isnull=True).values_list('training_date', flat=True):
        if training_date is not None:
            years.add(training_date.year if training_date.month >= 4 else training_date.year - 1)

    for upload_year in UploadBatch.objects.exclude(upload_year__isnull=True).values_list('upload_year', flat=True):
        if upload_year is not None:
            years.add(int(upload_year))

    # Always include a wide range from 2024 to at least 2040
    for y in range(2024, 2041):
        years.add(y)

    available_years = sorted(years)

    financial_year_options = [
        (year, f"{year}-{str(year + 1)[-2:]}") for year in available_years
    ]
    return available_years, financial_year_options


def _safe_series(series):
    return list(series.index.astype(str)), list(series.values.astype(float)) if hasattr(series, 'values') else list(series.values)


def _build_assignment_dataframe(df, training_groups, employee_column_map, batch):
    if df.empty or not training_groups:
        return pd.DataFrame(columns=[
            '__employee_key', '__employee_id', '__employee_t_number', '__employee_name', '__employee_psa',
            '__upload_year', '__batch_id', 'training_name', 'training_status'
        ])

    df = df.fillna('')
    df = df.copy()
    df['__employee_id'] = df[employee_column_map.get('employee_id', '')] if employee_column_map.get('employee_id') in df.columns else ''
    df['__employee_t_number'] = df[employee_column_map.get('t_number', '')] if employee_column_map.get('t_number') in df.columns else ''
    df['__employee_name'] = df[employee_column_map.get('name', '')] if employee_column_map.get('name') in df.columns else ''
    df['__employee_psa'] = df[employee_column_map.get('psa', '')] if employee_column_map.get('psa') in df.columns else ''

    for col in ['__employee_id', '__employee_t_number', '__employee_name', '__employee_psa']:
        if isinstance(df[col].dtype, object):
            df[col] = df[col].astype(str).str.strip()
        else:
            df[col] = df[col].astype(str).str.strip()

    df['__employee_key'] = df['__employee_t_number']
    df.loc[df['__employee_key'] == '', '__employee_key'] = df['__employee_id']
    df.loc[df['__employee_key'] == '', '__employee_key'] = df['__employee_name']
    df['__employee_key'] = df['__employee_key'].fillna('').astype(str).str.strip()
    df['__upload_year'] = batch.upload_year
    df['__batch_id'] = batch.pk

    # Filter out completely empty rows (no employee identifier at all)
    df = df[df['__employee_key'] != '']
    if df.empty:
        return pd.DataFrame(columns=[
            '__employee_key', '__employee_id', '__employee_t_number', '__employee_name', '__employee_psa',
            '__upload_year', '__batch_id', 'training_name', 'training_status'
        ])

    assignments = []
    for training_name, columns in training_groups.items():
        status_col = columns.get('status')
        if status_col not in df.columns:
            continue

        assignment_rows = df[[
            '__employee_key', '__employee_id', '__employee_t_number', '__employee_name', '__employee_psa',
            '__upload_year', '__batch_id'
        ]].copy()
        assignment_rows['training_name'] = training_name
        # Apply build_status: blank/null/empty -> 'Not Assigned', recognized -> Completed/Pending/etc.
        assignment_rows['training_status'] = df[status_col].apply(_normalize_status_value)
        assignments.append(assignment_rows)

    if not assignments:
        return pd.DataFrame(columns=[
            '__employee_key', '__employee_id', '__employee_t_number', '__employee_name', '__employee_psa',
            '__upload_year', '__batch_id', 'training_name', 'training_status'
        ])

    return pd.concat(assignments, ignore_index=True)


def _filter_assignments_dataframe(assignments_df, training, employee, psa, status, from_year, to_year):
    if assignments_df.empty:
        return assignments_df

    if training is not None:
        training_name = TrainingProgram.objects.filter(pk=training).values_list('name', flat=True).first()
        if training_name:
            assignments_df = assignments_df[assignments_df['training_name'] == training_name]
        else:
            return assignments_df.iloc[0:0]

    if employee is not None:
        employee_obj = Employee.objects.filter(pk=employee).first()
        if employee_obj is not None:
            if employee_obj.t_number:
                assignments_df = assignments_df[assignments_df['__employee_t_number'] == str(employee_obj.t_number).strip()]
            elif employee_obj.employee_id:
                assignments_df = assignments_df[assignments_df['__employee_id'] == str(employee_obj.employee_id).strip()]
            else:
                assignments_df = assignments_df[assignments_df['__employee_name'] == str(employee_obj.name).strip()]
        else:
            return assignments_df.iloc[0:0]

    if psa is not None:
        psa_obj = PSA.objects.filter(pk=psa).first()
        if psa_obj is not None:
            psa_name = str(psa_obj.name).strip().lower()
            assignments_df = assignments_df[assignments_df['__employee_psa'].str.strip().str.lower() == psa_name]
        else:
            return assignments_df.iloc[0:0]

    if status is not None and status != 'All' and status != '':
        if status == 'Not Assigned':
            assignments_df = assignments_df[assignments_df['training_status'].apply(_is_not_assigned_status)]
        else:
            assignments_df = assignments_df[assignments_df['training_status'] == status]

    if from_year is not None:
        assignments_df = assignments_df[assignments_df['__upload_year'] >= from_year]
    if to_year is not None:
        assignments_df = assignments_df[assignments_df['__upload_year'] <= to_year]

    return assignments_df


def _count_distinct_psas(assignments_df):
    if assignments_df.empty or '__employee_psa' not in assignments_df.columns:
        return 0
    psa_series = assignments_df['__employee_psa'].dropna().astype(str).str.strip()
    psa_series = psa_series[psa_series != '']
    return int(psa_series.nunique())


def _summarize_status_counts(status_series, total_count=None):
    normalized = status_series.fillna('').astype(str).str.strip().apply(_normalize_status_value)
    total = int(total_count if total_count is not None else len(normalized))
    completed_trainings = int((normalized == 'Completed').sum())
    pending_trainings = int((normalized == 'Pending').sum())
    overdue_trainings = int((normalized == 'Overdue').sum())
    not_assigned_trainings = int((normalized == 'Not Assigned').sum())
    return {
        'completed_trainings': completed_trainings,
        'pending_trainings': pending_trainings,
        'overdue_trainings': overdue_trainings,
        'not_assigned_trainings': not_assigned_trainings,
    }


def _build_metrics_from_assignments(assignments_df, total_psas=None):
    if assignments_df.empty:
        return {
            'total_employees': 0,
            'total_training_records': 0,
            'total_training_programs': 0,
            'total_training_assignments': 0,
            'total_psas': 0,
            'completed_trainings': 0,
            'pending_trainings': 0,
            'overdue_trainings': 0,
            'not_assigned_trainings': 0,
            'compliance_percentage': 0.0,
            'training_gap_count': 0,
            'status_pie_labels': [],
            'status_pie_values': [],
            'department_labels': [],
            'department_values': [],
            'psa_labels': [],
            'psa_values': [],
            'trend_labels': [],
            'trend_values': [],
        }

    total_employees = int(assignments_df['__employee_key'].nunique())
    total_training_assignments = int(len(assignments_df))
    total_training_programs = int(assignments_df['training_name'].nunique())
    total_psas = total_psas if total_psas is not None else _count_distinct_psas(assignments_df)

    status_counts = _summarize_status_counts(assignments_df['training_status'], total_training_assignments)
    completed_trainings = status_counts['completed_trainings']
    pending_trainings = status_counts['pending_trainings']
    overdue_trainings = status_counts['overdue_trainings']
    not_assigned_trainings = status_counts['not_assigned_trainings']

    total = total_training_assignments

    def _pct(count):
        return round((count / total * 100), 1) if total > 0 else 0

    status_pie_labels = [
        f"Completed\n{_pct(completed_trainings)}%\n{completed_trainings}",
        f"Pending\n{_pct(pending_trainings)}%\n{pending_trainings}",
        f"Not Assigned\n{_pct(not_assigned_trainings)}%\n{not_assigned_trainings}",
    ]
    status_pie_values = [completed_trainings, pending_trainings, not_assigned_trainings]

    # Calculate compliance percentage and training gap count dynamically from the assignment dataframe
    completed = int((assignments_df['training_status'] == 'Completed').sum())
    compliance_percentage = round((completed / total * 100), 2) if total > 0 else 0.0
    training_gap_count = int((assignments_df['training_status'] != 'Completed').sum())

    return {
        'total_employees': total_employees,
        'total_training_records': total_training_assignments,
        'total_training_programs': total_training_programs,
        'total_training_assignments': total_training_assignments,
        'total_psas': total_psas,
        'completed_trainings': completed_trainings,
        'pending_trainings': pending_trainings,
        'overdue_trainings': overdue_trainings,
        'not_assigned_trainings': not_assigned_trainings,
        'compliance_percentage': compliance_percentage,
        'training_gap_count': training_gap_count,
        'status_pie_labels': status_pie_labels,
        'status_pie_values': status_pie_values,
        'department_labels': [],
        'department_values': [],
        'psa_labels': [],
        'psa_values': [],
        'trend_labels': [],
        'trend_values': [],
    }


def build_dashboard_metrics(batch: Optional[UploadBatch] = None, training: Optional[int] = None,
                            employee: Optional[int] = None, psa: Optional[int] = None,
                            status: Optional[str] = None, from_year: Optional[int] = None,
                            to_year: Optional[int] = None, allowed_shops = None):
    # Determine which batches to include
    if batch is not None:
        # Specific batch requested (e.g. View Analytics page)
        batches = UploadBatch.objects.filter(pk=batch.pk)
    elif any([training, employee, psa, status, from_year, to_year]):
        # Filtered view: only approved batches with files
        batches = UploadBatch.objects.filter(
            uploaded_files__isnull=False,
            approval_status='Approved',
            status=UploadBatch.STATUS_COMPLETED,
        )
        if from_year is not None:
            batches = batches.filter(upload_year__gte=from_year)
        if to_year is not None:
            batches = batches.filter(upload_year__lte=to_year)
    else:
        # Global dashboard: only the latest approved batch with files
        latest_batch = UploadBatch.objects.filter(
            uploaded_files__isnull=False,
            approval_status='Approved',
            status=UploadBatch.STATUS_COMPLETED,
        ).order_by('-created_at').first()
        batches = UploadBatch.objects.filter(pk=latest_batch.pk) if latest_batch else UploadBatch.objects.none()

    # Only query EmployeeTraining from approved batches (or the specific batch)
    valid_batch_ids = list(batches.values_list('pk', flat=True))

    query = EmployeeTraining.objects.select_related(
        'employee', 'training', 'employee__department', 'employee__cost_center', 'employee__psa', 'employee__fic'
    )

    if allowed_shops is not None:
        query = query.filter(employee__shop__in=allowed_shops)

    if batch is not None:
        query = query.filter(upload_batch=batch)
    else:
        # Only include EmployeeTraining records from valid (approved) batches
        query = query.filter(upload_batch_id__in=valid_batch_ids)

    if training:
        query = query.filter(training_id=training)
    if employee:
        query = query.filter(employee_id=employee)
    if psa:
        query = query.filter(employee__psa_id=psa)
    query = _apply_financial_year_filter(query, from_year=from_year, to_year=to_year)

    records = list(query.values(
        'employee',
        'employee__name',
        'employee__employee_id',
        'employee__t_number',
        'employee__department__name',
        'employee__shop__name',
        'employee__cost_center__code',
        'employee__grade_band',
        'employee__psa__name',
        'employee__fic__name',
        'training',
        'training__name',
        'status',
        'completion_percentage',
        'due_date',
        'completion_date',
        'upload_batch__title',
        'upload_batch__created_at',
    ))

    df = pd.DataFrame(records)
    if not df.empty:
        df['normalized_status'] = df['status'].fillna('').astype(str).str.strip().apply(_normalize_status_value)

    if status and status != 'All':
        if status == 'Not Assigned':
            df = df[df['normalized_status'] == 'Not Assigned'] if not df.empty else df
        else:
            df = df[df['normalized_status'] == status] if not df.empty else df

    active_batches = UploadBatch.objects.filter(status=UploadBatch.STATUS_COMPLETED, approval_status='Approved').count()
    latest_batches = UploadBatch.objects.filter(approval_status='Approved').order_by('-created_at')[:5]

    assignment_frames = []
    for batch_obj in batches.distinct():
        latest_file = batch_obj.uploaded_files.order_by('-uploaded_at').first()
        if not latest_file:
            continue
        try:
            df_file = _read_upload_file(latest_file.file.path)
        except Exception:
            continue
        if df_file is None or df_file.empty:
            continue
        training_groups = detect_training_groups(list(df_file.columns))
        if not training_groups:
            continue
        employee_column_map = detect_employee_columns(list(df_file.columns), {h for g in training_groups.values() for h in g.values()})
        if 't_number' not in employee_column_map and 'employee_id' not in employee_column_map:
            continue
        assignment_frames.append(_build_assignment_dataframe(df_file, training_groups, employee_column_map, batch_obj))

    if assignment_frames and df.empty:
        all_assignments_df = pd.concat(assignment_frames, ignore_index=True)
        if allowed_shops is not None:
            allowed_t_numbers = set(Employee.objects.filter(shop__in=allowed_shops).values_list('t_number', flat=True))
            allowed_emp_ids = set(Employee.objects.filter(shop__in=allowed_shops).values_list('employee_id', flat=True))
            allowed_t_numbers_str = {str(x).strip() for x in allowed_t_numbers if x}
            allowed_emp_ids_str = {str(x).strip() for x in allowed_emp_ids if x}
            mask = (
                all_assignments_df['__employee_t_number'].astype(str).str.strip().isin(allowed_t_numbers_str) |
                all_assignments_df['__employee_id'].astype(str).str.strip().isin(allowed_emp_ids_str)
            )
            all_assignments_df = all_assignments_df[mask]

        total_psas = _count_distinct_psas(all_assignments_df)
        assignments_df = _filter_assignments_dataframe(all_assignments_df, training, employee, psa, status, from_year, to_year)
        metrics = _build_metrics_from_assignments(assignments_df, total_psas=total_psas)
        metrics['total_shops'] = int(df['employee__shop__name'].fillna('').astype(str).str.strip().nunique()) if not df.empty else 0
        metrics['latest_batches'] = latest_batches
        metrics['active_batches'] = active_batches
        return metrics

    if df.empty:
        return {
            'total_employees': 0,
            'total_training_records': 0,
            'total_training_programs': 0,
            'total_training_assignments': 0,
            'total_psas': 0,
            'total_shops': 0,
            'completed_trainings': 0,
            'pending_trainings': 0,
            'overdue_trainings': 0,
            'not_assigned_trainings': 0,
            'compliance_percentage': 0,
            'training_gap_count': 0,
            'active_batches': active_batches,
            'status_pie_labels': [],
            'status_pie_values': [],
            'department_labels': [],
            'department_values': [],
            'psa_labels': [],
            'psa_values': [],
            'trend_labels': [],
            'trend_values': [],
            'latest_batches': latest_batches,
        }

    total_employees = int(df['employee'].dropna().nunique())
    total_training_records = int(df.shape[0])
    total_training_programs = int(df['training'].dropna().nunique())
    total_training_assignments = total_training_records

    psa_series = df['employee__psa__name'].fillna('').astype(str).str.strip()
    total_psas = int(psa_series[psa_series != ''].nunique())
    shop_series = df['employee__shop__name'].fillna('').astype(str).str.strip()
    total_shops = int(shop_series[shop_series != ''].nunique())

    status_series = df['normalized_status'] if 'normalized_status' in df.columns else df['status']
    status_counts = _summarize_status_counts(status_series, len(df))
    completed_trainings = status_counts['completed_trainings']
    pending_trainings = status_counts['pending_trainings']
    overdue_trainings = status_counts['overdue_trainings']
    not_assigned_trainings = status_counts['not_assigned_trainings']
    total = len(df)

    def _pct(count):
        return round((count / total * 100), 1) if total > 0 else 0

    status_pie_labels = [
        f"Completed\n{_pct(completed_trainings)}%\n{completed_trainings}",
        f"Pending\n{_pct(pending_trainings)}%\n{pending_trainings}",
        f"Not Assigned\n{_pct(not_assigned_trainings)}%\n{not_assigned_trainings}",
    ]
    status_pie_values = [completed_trainings, pending_trainings, not_assigned_trainings]

    compliance_percentage = round((completed_trainings / total * 100), 2) if total > 0 else 0.0
    training_gap_count = total - completed_trainings

    department_scores = df.groupby('employee__department__name')['completion_percentage'].mean().round(2)
    department_scores = department_scores.sort_values(ascending=False)
    psa_scores = df.groupby('employee__psa__name')['completion_percentage'].mean().round(2)
    psa_scores = psa_scores.sort_values(ascending=False)
    trend_series = pd.to_datetime(df['upload_batch__created_at']).dt.strftime('%b %Y').value_counts().sort_index()

    return {
        'total_employees': total_employees,
        'total_training_records': total_training_records,
        'total_training_programs': total_training_programs,
        'total_training_assignments': total_training_assignments,
        'total_psas': total_psas,
        'total_shops': total_shops,
        'completed_trainings': completed_trainings,
        'pending_trainings': pending_trainings,
        'not_assigned_trainings': not_assigned_trainings,
        'overdue_trainings': overdue_trainings,
        'compliance_percentage': compliance_percentage,
        'training_gap_count': training_gap_count,
        'status_pie_labels': status_pie_labels,
        'status_pie_values': status_pie_values,
        'department_labels': [str(x) for x in department_scores.index],
        'department_values': [float(x) for x in department_scores.values],
        'psa_labels': [str(x) for x in psa_scores.index],
        'psa_values': [float(x) for x in psa_scores.values],
        'trend_labels': [str(x) for x in trend_series.index],
        'trend_values': [int(x) for x in trend_series.values],
        'latest_batches': latest_batches,
        'active_batches': active_batches,
    }


def create_analytics_snapshot(batch: UploadBatch) -> AnalyticsSnapshot:
    """
    Create or update analytics snapshot for an upload batch.
    Called when a batch is completed to store historical analytics.
    """
    # Calculate metrics for this batch
    metrics = build_dashboard_metrics(batch=batch)
    
    # Get filter options available for this batch
    batch_trainings = EmployeeTraining.objects.filter(upload_batch=batch).select_related(
        'employee', 'training', 'employee__psa'
    )
    
    psa_options = list(
        batch_trainings.values_list('employee__psa__id', 'employee__psa__name')
        .distinct()
        .exclude(employee__psa__id__isnull=True)
    )
    psa_options = [{'id': id, 'name': name} for id, name in psa_options if id is not None]
    
    employee_options = list(
        batch_trainings.values_list('employee__id', 'employee__name')
        .distinct()
    )
    employee_options = [{'id': id, 'name': name} for id, name in employee_options]
    
    training_options = list(
        batch_trainings.values_list('training__id', 'training__name')
        .distinct()
    )
    training_options = [{'id': id, 'name': name} for id, name in training_options]
    
    status_options = list(
        batch_trainings.values_list('status', flat=True)
        .distinct()
        .exclude(status__isnull=True)
    )
    
    # Create or update snapshot
    snapshot, created = AnalyticsSnapshot.objects.update_or_create(
        upload_batch=batch,
        defaults={
            'total_employees': metrics['total_employees'],
            'total_psas': metrics['total_psas'],
            'total_training_programs': metrics['total_training_programs'],
            'total_training_assignments': metrics['total_training_assignments'],
            'completed_trainings': metrics['completed_trainings'],
            'pending_trainings': metrics['pending_trainings'],
            'completed_percentage': metrics['status_pie_values'][0] if len(metrics['status_pie_values']) > 0 else 0,
            'pending_percentage': metrics['status_pie_values'][1] if len(metrics['status_pie_values']) > 1 else 0,
            'status_pie_labels': metrics['status_pie_labels'],
            'status_pie_values': metrics['status_pie_values'],
            'department_labels': metrics['department_labels'],
            'department_values': metrics['department_values'],
            'psa_labels': metrics['psa_labels'],
            'psa_values': metrics['psa_values'],
            'psa_options': psa_options,
            'employee_options': employee_options,
            'training_options': training_options,
            'status_options': status_options,
        }
    )
    
    return snapshot


def get_analytics_snapshot_data(batch: UploadBatch, training: Optional[int] = None,
                                 employee: Optional[int] = None, psa: Optional[int] = None,
                                 status: Optional[str] = None):
    """
    Retrieve historical analytics for a specific upload batch with optional filters.
    Used for the historical analytics view.
    """
    # Get the snapshot
    snapshot = batch.analytics_snapshot
    
    # If filters are applied, recalculate metrics with those filters
    if training or employee or psa or status:
        return build_dashboard_metrics(batch=batch, training=training, employee=employee, psa=psa, status=status)
    
    # Otherwise return snapshot data
    return {
        'total_employees': snapshot.total_employees,
        'total_training_records': batch.total_records,
        'total_training_programs': snapshot.total_training_programs,
        'total_training_assignments': snapshot.total_training_assignments,
        'total_psas': snapshot.total_psas,
        'completed_trainings': snapshot.completed_trainings,
        'pending_trainings': snapshot.pending_trainings,
        'completed_percentage': snapshot.completed_percentage,
        'pending_percentage': snapshot.pending_percentage,
        'status_pie_labels': snapshot.status_pie_labels,
        'status_pie_values': snapshot.status_pie_values,
        'department_labels': snapshot.department_labels,
        'department_values': snapshot.department_values,
        'psa_labels': snapshot.psa_labels,
        'psa_values': snapshot.psa_values,
        'psa_options': snapshot.psa_options,
        'employee_options': snapshot.employee_options,
        'training_options': snapshot.training_options,
        'status_options': snapshot.status_options,
    }
