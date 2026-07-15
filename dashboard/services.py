import csv
import io
import math
import re
from datetime import date, datetime

import pandas as pd
from django.db import transaction
from django.db.models import Q
from django.utils import timezone as dj_timezone
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .models import (
    Attendance,
    CostCenter,
    Department,
    Employee,
    EmployeeTraining,
    FIC,
    PSA,
    Shop,
    TrainingAssignment,
    TrainingProgram,
    UploadAuditTrail,
    UploadBatch,
    UploadedFile,
)
from .utils import build_status, normalize_header, parse_date, parse_float

EMPLOYEE_COLUMNS = {
    'employee id': 'employee_id',
    'employee number': 'employee_id',
    'emp id': 'employee_id',
    'emp number': 'employee_id',
    't number': 't_number',
    'tno': 't_number',
    't no': 't_number',
    'tnumber': 't_number',
    'tally number': 'tally_number',
    'tally': 'tally_number',
    'complete name': 'name',
    'employee name': 'name',
    'name': 'name',
    'department': 'department',
    'cost center': 'cost_center',
    'cost ctr': 'cost_center',
    'grade band': 'grade_band',
    'personnel subarea': 'psa',
    'personnel sub area': 'psa',
    'personnel sub-area': 'psa',
    'personnel area': 'psa',
    'psa name': 'psa',
    'psa code': 'psa',
    'plant': 'psa',
    'plant name': 'psa',
    'plant code': 'psa',
    'shop': 'psa',
    'subarea': 'psa',
    'sub area': 'psa',
    'psa': 'psa',
    'fic': 'fic',
    'designation': 'designation',
    'employment status': 'employment_status',
    'due date': 'due_date',
    'completion date': 'completion_date',
}

TRAINING_PATTERN = re.compile(r'^(.*?)(?:\s*[-_:]?\s*)(target|actual|status)$', re.IGNORECASE)


def _read_upload_file(file_path: str):
    if file_path.lower().endswith('.xlsx'):
        return pd.read_excel(file_path)
    return pd.read_csv(file_path)


def _format_workbook_cell(value):
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    return str(value)


def get_workbook_preview(file_path: str):
    sheets = []
    if file_path.lower().endswith('.xlsx'):
        workbook = load_workbook(filename=file_path, read_only=True, data_only=True)
        for sheet in workbook.worksheets:
            rows = []
            max_col = sheet.max_column
            for row in sheet.iter_rows(values_only=True):
                values = [_format_workbook_cell(cell) for cell in row]
                if len(values) < max_col:
                    values.extend([''] * (max_col - len(values)))
                rows.append(values)
            sheets.append({'name': sheet.title, 'rows': rows})
    else:
        with open(file_path, newline='', encoding='utf-8') as csvfile:
            reader = csv.reader(csvfile)
            rows = [[_format_workbook_cell(cell) for cell in row] for row in reader]
        sheets.append({'name': 'Sheet1', 'rows': rows})
    return sheets


def _coerce_export_value(value):
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        return stripped
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and math.isnan(value):
            return None
        return value
    if isinstance(value, (datetime, date)):
        return value.strftime('%Y-%m-%d')
    return str(value)


def _normalize_header_value(value):
    if value is None:
        return ''
    return str(value).strip().lower()


def _canonicalize_with_metrics(val):
    if val is None:
        return ''
    text = str(val).strip().lower()
    # Replace non-alphanumeric with spaces to expose word boundaries
    text = re.sub(r'[^a-z0-9]', ' ', text)
    # Replace abbreviations
    words = text.split()
    normalized_words = []
    for w in words:
        if w in ('stat', 'status'):
            normalized_words.append('status')
        elif w in ('act', 'actual'):
            normalized_words.append('actual')
        elif w in ('tgt', 'target'):
            normalized_words.append('target')
        else:
            normalized_words.append(w)
    return ''.join(normalized_words)


def _canonicalize_name_or_id(val):
    if val is None:
        return ''
    return re.sub(r'[^a-z0-9]', '', str(val).strip().lower())


def _find_cell_reference(sheet, field_name, employee_name='', employee_id='', row_hint=None):
    canonical_alias_groups = [
        # Employee name
        {'employeename', 'name', 'employee', 'completename', 'fullname'},
        # T number
        {'tnumber', 'tno', 'tallynumber', 'tally'},
        # Employee ID
        {'employeeid', 'empid', 'empnumber', 'employeenumber', 'id'},
        # Department
        {'department', 'dept', 'deptname', 'departmentname'},
        # Cost center
        {'costcenter', 'costcentercode', 'costctr', 'cc'},
        # Grade band
        {'gradeband', 'grade', 'band'},
        # PSA
        {'psa', 'psaname', 'psacode', 'personnelsubarea', 'personnelarea', 'plant', 'subarea'},
        # FIC
        {'fic', 'ficname', 'ficcode'},
        # Designation
        {'designation', 'role', 'title', 'jobtitle'},
        # Employment status
        {'employmentstatus', 'status'},
        # Date joined
        {'datejoined', 'joiningdate', 'doj'},
        # Due date
        {'duedate', 'due'},
        # Completion date
        {'completiondate', 'completeddate'},
        # Attendance/Training details
        {'attendancestatus', 'status'},
        {'durationhours', 'duration'},
        {'trainername', 'trainer'},
        {'location'},
        {'remarks', 'comment'},
    ]

    # 1. Canonicalize field_name
    canonical_field = _canonicalize_with_metrics(field_name)

    # 2. Build candidates set (in canonical form)
    candidates = {canonical_field}
    for group in canonical_alias_groups:
        if canonical_field in group:
            candidates.update(group)
            break

    header_row = None
    header_values_canonical = []
    # Search the first 30 rows for a matching header row
    for row_idx in range(1, min(sheet.max_row, 30) + 1):
        row_values = [cell.value for cell in sheet[row_idx]]
        canonical_vals = [_canonicalize_with_metrics(val) for val in row_values]
        # Check if any canonical val matches our candidates
        matching_indices = [i for i, val in enumerate(canonical_vals) if val in candidates]
        if matching_indices:
            header_row = row_idx
            header_values_canonical = canonical_vals
            break

    if header_row is None:
        return None

    target_col = None
    # Prioritize exact match of canonical_field
    for col_idx, val in enumerate(header_values_canonical, start=1):
        if val == canonical_field:
            target_col = col_idx
            break

    # If not found, try matching any candidate in candidates
    if target_col is None:
        for col_idx, val in enumerate(header_values_canonical, start=1):
            if val in candidates:
                target_col = col_idx
                break

    # Fallback to substring matching in headers
    if target_col is None:
        for col_idx, val in enumerate(header_values_canonical, start=1):
            if val and (canonical_field in val or val in canonical_field):
                target_col = col_idx
                break

    if target_col is None:
        return None

    names = [employee_name] if isinstance(employee_name, str) else list(employee_name or [])
    ids = [employee_id] if isinstance(employee_id, str) else list(employee_id or [])
    names = [n for n in names if n]
    ids = [i for i in ids if i]

    names_canonical = [_canonicalize_name_or_id(n) for n in names if n]
    ids_canonical = [_canonicalize_name_or_id(i) for i in ids if i]

    start_row = header_row + 1
    # First pass: try exact canonical matches on employee name or ID
    for row_idx in range(start_row, sheet.max_row + 1):
        row_values = [cell.value for cell in sheet[row_idx]]
        if row_hint is not None and row_idx != row_hint:
            continue
        if not any(value is not None and str(value).strip() for value in row_values):
            continue

        row_values_canonical = [_canonicalize_name_or_id(val) for val in row_values]

        if names_canonical and any(val in names_canonical for val in row_values_canonical):
            return f'{sheet.cell(row=row_idx, column=target_col).column_letter}{row_idx}'
        if ids_canonical and any(val in ids_canonical for val in row_values_canonical):
            return f'{sheet.cell(row=row_idx, column=target_col).column_letter}{row_idx}'

    # Second pass: fallback to substring matching in row text
    for row_idx in range(start_row, sheet.max_row + 1):
        row_values = [cell.value for cell in sheet[row_idx]]
        if row_hint is not None and row_idx != row_hint:
            continue
        if not any(value is not None and str(value).strip() for value in row_values):
            continue

        row_values_canonical = [_canonicalize_name_or_id(val) for val in row_values]
        row_text_canonical = ''.join(row_values_canonical)

        if names_canonical and any(n in row_text_canonical for n in names_canonical):
            return f'{sheet.cell(row=row_idx, column=target_col).column_letter}{row_idx}'
        if ids_canonical and any(i in row_text_canonical for i in ids_canonical):
            return f'{sheet.cell(row=row_idx, column=target_col).column_letter}{row_idx}'

    # Third pass: find first non-empty data row if no employee matches
    for row_idx in range(start_row, sheet.max_row + 1):
        row_values = [cell.value for cell in sheet[row_idx]]
        if any(value is not None and str(value).strip() for value in row_values):
            return f'{sheet.cell(row=row_idx, column=target_col).column_letter}{row_idx}'

    fallback_row = header_row + 1
    return f'{sheet.cell(row=fallback_row, column=target_col).column_letter}{fallback_row}'


def _apply_audit_entry_to_workbook(workbook, audit_entry):
    sheet_name = audit_entry.sheet_name
    sheet = None
    cell_ref = None

    # Gather all identifier candidates
    emp_ids = []
    if audit_entry.employee_reference:
        emp_ids.append(audit_entry.employee_reference)
    if audit_entry.employee:
        for attr in ('employee_id', 't_number', 'tally_number'):
            val = getattr(audit_entry.employee, attr, None)
            if val and str(val) not in emp_ids:
                emp_ids.append(str(val))

    emp_names = []
    if audit_entry.employee_name:
        emp_names.append(audit_entry.employee_name)
    if audit_entry.employee and audit_entry.employee.name and audit_entry.employee.name not in emp_names:
        emp_names.append(audit_entry.employee.name)
    # Fallback to old name when updating the name field, so workbook rows can still be found
    field_name_lower = (audit_entry.field_name or '').lower()
    if field_name_lower in ('name', 'employee name', 'complete name') and audit_entry.old_value:
        if audit_entry.old_value not in emp_names:
            emp_names.append(audit_entry.old_value)
    elif 'name' in field_name_lower and audit_entry.old_value:
        if audit_entry.old_value not in emp_names:
            emp_names.append(audit_entry.old_value)

    # 1. Try finding in the designated sheet first
    if sheet_name and sheet_name in workbook.sheetnames:
        candidate_sheet = workbook[sheet_name]
        cell_ref = _find_cell_reference(candidate_sheet, audit_entry.field_name, employee_name=emp_names, employee_id=emp_ids)
        if cell_ref:
            sheet = candidate_sheet

    # 2. If not found in designated sheet (or designated sheet doesn't exist), search all sheets
    if not cell_ref:
        for name in workbook.sheetnames:
            candidate_sheet = workbook[name]
            cell_ref = _find_cell_reference(candidate_sheet, audit_entry.field_name, employee_name=emp_names, employee_id=emp_ids)
            if cell_ref:
                sheet = candidate_sheet
                break

    if not sheet or not cell_ref:
        return False

    target_cell = sheet[cell_ref]
    target_cell.value = _coerce_export_value(audit_entry.new_value)
    # Highlight with Light Yellow (Hex FFFFCC)
    target_cell.fill = PatternFill(start_color='FFFFCC', end_color='FFFFCC', fill_type='solid')
    # Keep original font, borders, and alignment intact (by not overwriting target_cell.font, border, or alignment)
    return True


def sync_workbook_changes(batch, uploaded_file):
    if not uploaded_file or not uploaded_file.file:
        return False
    try:
        workbook_path = uploaded_file.file.path
        workbook = load_workbook(filename=workbook_path, data_only=False)
        
        audit_entries = UploadAuditTrail.objects.filter(batch=batch, uploaded_file=uploaded_file).order_by('updated_on', 'pk')
        
        any_applied = False
        for audit_entry in audit_entries:
            if _apply_audit_entry_to_workbook(workbook, audit_entry):
                any_applied = True
                
        if any_applied:
            workbook.save(workbook_path)
            return True
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.exception("Error syncing workbook changes: %s", str(e))
    return False



def log_upload_change(batch, uploaded_file, employee, sheet_name, field_name, old_value, new_value, updated_by, employee_id='', employee_name=''):
    if batch is None and uploaded_file is not None:
        batch = uploaded_file.batch
    if batch is None and uploaded_file is None:
        return None

    employee_reference = str(employee_id or '').strip()
    if not employee_reference and employee is not None:
        for attr in ('employee_id', 't_number', 'tally_number'):
            value = getattr(employee, attr, None)
            if value not in (None, ''):
                employee_reference = str(value).strip()
                break
        if not employee_reference:
            employee_reference = str(getattr(employee, 'pk', '') or '').strip()

    if not employee_reference:
        raise ValueError('Cannot create upload change record without a valid employee reference.')

    return UploadAuditTrail.objects.create(
        batch=batch,
        uploaded_file=uploaded_file,
        employee=employee,
        employee_name=employee_name or (employee.name if employee else ''),
        employee_reference=employee_reference,
        sheet_name=sheet_name or '',
        field_name=field_name or '',
        old_value=str(old_value or ''),
        new_value=str(new_value or ''),
        updated_by=updated_by or 'system',
    )


def export_updated_upload_workbook(batch, uploaded_file):
    if not uploaded_file.file:
        raise ValueError('No uploaded workbook is available for export.')

    source_path = uploaded_file.file.path
    workbook = load_workbook(filename=source_path, data_only=False)

    audit_entries = UploadAuditTrail.objects.filter(batch=batch, uploaded_file=uploaded_file).order_by('updated_on', 'pk')

    for audit_entry in audit_entries:
        _apply_audit_entry_to_workbook(workbook, audit_entry)

    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)
    return output.getvalue()


def _validate_upload(df, column_names, employee_column_map, training_groups):
    errors = []
    if df.empty:
        errors.append('The uploaded file does not contain any rows.')
    if not employee_column_map:
        errors.append('The uploaded file must contain employee fields such as T Number, Employee ID, or Employee Name.')
    if 't_number' not in employee_column_map:
        errors.append('T Number (T_No) column is required for employee identification.')
    if not training_groups:
        errors.append('The uploaded file must contain dynamic training columns with Target, Actual, and Status values.')
    if errors:
        raise ValueError(' '.join(errors))


def _validate_tni_row(row, employee_column_map, training_groups, row_number):
    errors = []
    t_number_col = employee_column_map.get('t_number')
    t_number = str(row.get(t_number_col, '')).strip() if t_number_col else ''
    if not t_number:
        errors.append(f'Row {row_number}: missing T Number (T_No).')
    return errors


def _row_has_training_values(training_group, row):
    return any(str(row.get(training_group.get(col), '')).strip() for col in ('target', 'actual', 'status'))


def detect_training_groups(columns):
    training_groups = {}
    ignored_headers = {'sr no', 'unique list', 'training assigned'}
    for header in columns:
        normalized = normalize_header(header)
        if normalized in ignored_headers:
            continue
        match = TRAINING_PATTERN.match(normalized)
        if match:
            name, metric = match.groups()
            training_name = name.strip().title()
            group = training_groups.setdefault(training_name, {})
            group[metric.lower()] = header
            continue

        parts = normalized.split()
        metric_tokens = {'target', 'actual', 'status', 'tgt', 'act', 'stat'}
        if any(tok in parts for tok in metric_tokens):
            metric = next((p for p in parts if p in metric_tokens), None)
            remaining = [p for p in parts if p not in metric_tokens]
            if metric and remaining:
                training_name = ' '.join(remaining).strip().title()
                group = training_groups.setdefault(training_name, {})
                group[metric.lower()] = header
    return {name: group for name, group in training_groups.items() if {'target', 'actual', 'status'}.issubset(set(group.keys()))}


def detect_employee_columns(columns, training_headers=None):
    if training_headers is None:
        training_headers = set()
    mapped = {}
    for header in columns:
        if header in training_headers:
            continue
        normalized = normalize_header(header)
        # Avoid matching training metrics/status words if they are in the header
        if any(tok in normalized.split() for tok in ('target', 'actual', 'status', 'tgt', 'act', 'stat')):
            continue
        for token, field in EMPLOYEE_COLUMNS.items():
            if token == normalized or re.search(rf"\b{re.escape(token)}\b", normalized):
                mapped[field] = header
                break
    return mapped


def get_or_create_lookup(model, value):
    if value is None:
        return None
    name = str(value).strip()
    if not name:
        return None
    # simple in-memory cache to avoid repeated DB get_or_create for identical names during a single upload
    if not hasattr(get_or_create_lookup, '_cache'):
        get_or_create_lookup._cache = {}
    cache = get_or_create_lookup._cache.setdefault(model.__name__, {})
    if name in cache:
        return cache[name]
    obj = model.objects.get_or_create(name=name)[0]
    cache[name] = obj
    return obj


_costcenter_cache = {}
def get_or_create_costcenter(code):
    if code is None:
        return None
    code_str = str(code).strip()
    if not code_str:
        return None
    if code_str in _costcenter_cache:
        return _costcenter_cache[code_str]
    obj = CostCenter.objects.get_or_create(code=code_str)[0]
    _costcenter_cache[code_str] = obj
    return obj


def _is_assignment_flag(value):
    if value is None:
        return False
    text = str(value).strip().lower()
    return text in ('yes', 'y', 'assigned', '1', 'true', 'x')


def compute_completion_percentage(target, actual, status):
    if target is not None and actual is not None:
        try:
            return min(max(round(actual / target * 100, 2), 0), 100)
        except Exception:
            return 0
    if status == 'Completed':
        return 100.0
    return 0.0


def _build_employee_data(employee_column_map, row):
    employee_data = {}
    for field, header in employee_column_map.items():
        employee_data[field] = row.get(header, '')
    return employee_data


def _ensure_training_program(training_name):
    return TrainingProgram.objects.get_or_create(name=training_name, defaults={'is_active': True})[0]


def parse_upload(file_path: str, sample_rows: int = 10):
    df = _read_upload_file(file_path)
    df = df.fillna('')
    column_names = list(df.columns)
    training_groups = detect_training_groups(column_names)
    training_headers = {h for g in training_groups.values() for h in g.values()}
    employee_column_map = detect_employee_columns(column_names, training_headers)
    _validate_upload(df, column_names, employee_column_map, training_groups)

    dup_keys = []
    if 'employee_id' in employee_column_map:
        dup_keys = [employee_column_map['employee_id']]
    elif 't_number' in employee_column_map:
        dup_keys = [employee_column_map['t_number']]

    duplicates = []
    duplicate_rows = []
    if dup_keys:
        dup_series = df.duplicated(subset=dup_keys, keep=False)
        duplicate_rows = df[dup_series].to_dict(orient='records')

    invalid_rows = []
    for index, row in df.iterrows():
        row_number = index + 2
        row_errors = _validate_tni_row(row, employee_column_map, training_groups, row_number)
        if row_errors:
            invalid_rows.append({'row_number': row_number, 'errors': row_errors})

    preview_data = df.head(sample_rows).to_dict(orient='records')
    sample_summary = {
        'rows': len(df),
        'training_count': len(training_groups),
        'duplicate_rows': len(duplicate_rows),
        'invalid_rows': len(invalid_rows),
    }

    return {
        'columns': column_names,
        'training_groups': training_groups,
        'employee_map': employee_column_map,
        'preview': preview_data,
        'duplicates': duplicate_rows,
        'invalid_rows': invalid_rows,
        'total_rows': len(df),
        'summary': sample_summary,
    }


def _resolve_employee(employee_data):
    employee_name = str(employee_data.get('name') or employee_data.get('employee_id') or 'Unknown').strip()
    employee_id = str(employee_data.get('employee_id') or '').strip() or None
    t_number = str(employee_data.get('t_number') or '').strip() or None
    defaults = {
        'name': employee_name,
        't_number': t_number,
        'tally_number': str(employee_data.get('tally_number') or '').strip(),
        'designation': str(employee_data.get('designation') or '').strip(),
        'employment_status': str(employee_data.get('employment_status') or '').strip(),
        'grade_band': str(employee_data.get('grade_band') or '').strip(),
    }
    department = get_or_create_lookup(Department, employee_data.get('department'))
    cost_center = None
    if employee_data.get('cost_center'):
        cost_center = get_or_create_costcenter(employee_data.get('cost_center'))
    psa = get_or_create_lookup(PSA, employee_data.get('psa'))
    if psa is None and employee_data.get('shop'):
        psa = get_or_create_lookup(PSA, employee_data.get('shop'))
    fic = get_or_create_lookup(FIC, employee_data.get('fic'))
    defaults.update({'department': department, 'cost_center': cost_center, 'psa': psa, 'fic': fic})

    if employee_id:
        return Employee.objects.update_or_create(employee_id=employee_id, defaults=defaults)[0]
    if t_number:
        return Employee.objects.update_or_create(t_number=t_number, defaults=defaults)[0]
    return Employee.objects.get_or_create(name=employee_name, defaults=defaults)[0]


def _row_due_date(employee_column_map, training_group, row):
    if 'due_date' in employee_column_map:
        return parse_date(row.get(employee_column_map['due_date']))
    return None


def _row_completion_date(employee_column_map, training_group, row):
    if 'completion_date' in employee_column_map:
        return parse_date(row.get(employee_column_map['completion_date']))
    return None


def _parse_training_record(employee_data, training_name, columns, employee_column_map, row):
    training_program = _ensure_training_program(training_name)
    raw_target = row.get(columns.get('target'))
    raw_actual = row.get(columns.get('actual'))
    status = build_status(row.get(columns.get('status')))

    target_flag = _is_assignment_flag(raw_target)
    actual_date = parse_date(raw_actual)
    if actual_date is not None:
        is_assigned = True
        target_value = None
        actual_value = None
        completion_date = actual_date
    else:
        target_value = parse_float(raw_target)
        actual_value = parse_float(raw_actual)
        is_assigned = target_flag
        completion_date = _row_completion_date(employee_column_map, columns, row)

    completion = compute_completion_percentage(target_value, actual_value, status)
    due_date = _row_due_date(employee_column_map, columns, row)
    return training_program, {
        'target': target_value,
        'actual': actual_value,
        'status': status,
        'completion_percentage': completion,
        'is_assigned': is_assigned,
        'due_date': due_date,
        'completion_date': completion_date,
    }


def apply_upload(file_path: str, batch: UploadBatch, allowed_shops=None):
    df = _read_upload_file(file_path)
    df = df.fillna('')
    column_names = list(df.columns)
    training_groups = detect_training_groups(column_names)
    training_headers = {h for g in training_groups.values() for h in g.values()}
    employee_column_map = detect_employee_columns(column_names, training_headers)
    _validate_upload(df, column_names, employee_column_map, training_groups)

    if df.empty:
        batch.status = UploadBatch.STATUS_FAILED
        batch.remarks = 'Upload file did not contain any rows.'
        batch.save()
        return {'processed': 0, 'skipped': 0, 'errors': ['Upload file did not contain any rows.']}

    # Silently filter out completely empty Excel rows (rows where all cells are blank/NaN/None/NaT)
    cleaned_rows = []
    for index, row in df.iterrows():
        is_empty_row = True
        for col in df.columns:
            val = str(row.get(col, '')).strip()
            if val and val.lower() not in ('nan', 'nat', 'none'):
                is_empty_row = False
                break
        if not is_empty_row:
            cleaned_rows.append(row)

    if not cleaned_rows:
        batch.status = UploadBatch.STATUS_FAILED
        batch.remarks = 'Upload file did not contain any valid data rows.'
        batch.save()
        return {'processed': 0, 'skipped': 0, 'errors': ['Upload file did not contain any valid data rows.']}

    # Re-create dataframe with only valid rows to keep record count accurate
    df = pd.DataFrame(cleaned_rows)

    batch.total_records = len(df)
    batch.save()

    row_errors = []
    processed = 0
    skipped = 0
    seen_t_numbers = set()
    allowed_shop_ids = None
    if allowed_shops is not None:
        allowed_shop_ids = set(allowed_shops.values_list('id', flat=True)) if hasattr(allowed_shops, 'values_list') else {getattr(shop, 'id', shop) for shop in allowed_shops}

    # Determine T numbers present in file and only load those employees to reduce DB cost
    t_number_col = employee_column_map.get('t_number')
    t_nos_in_file = [str(row.get(t_number_col, '')).strip() for _, row in df.iterrows() if t_number_col and str(row.get(t_number_col, '')).strip()]

    # Pre-load cache database lookups to optimize performance and prevent timeouts
    employees_by_t_no = {emp.t_number: emp for emp in Employee.objects.filter(t_number__in=t_nos_in_file)}
    training_programs_map = {tp.name: tp for tp in TrainingProgram.objects.all()}

    # Resolve all training programs in the file first to ensure they exist
    for name in training_groups.keys():
        if name not in training_programs_map:
            tp, _ = TrainingProgram.objects.get_or_create(name=name, defaults={'is_active': True})
            training_programs_map[name] = tp

    # Pre-load existing EmployeeTraining records to check for updates vs creates
    existing_ets = EmployeeTraining.objects.filter(employee__t_number__in=t_nos_in_file).select_related('employee', 'training')
    existing_et_cache = {(et.employee.t_number, et.training.name): et for et in existing_ets if et.employee.t_number}

    creates = []
    updates = []

    with transaction.atomic():
        # Clean up existing training records for this batch
        EmployeeTraining.objects.filter(upload_batch=batch).delete()

        for index, row in df.iterrows():
            row_number = index + 2
            errors = _validate_tni_row(row, employee_column_map, training_groups, row_number)
            t_number = str(row.get(t_number_col, '')).strip() if t_number_col else ''

            if t_number and t_number in seen_t_numbers:
                errors.append(f'Row {row_number}: duplicate T Number {t_number} in upload file.')
            if errors:
                row_errors.extend(errors)
                skipped += 1
                continue

            seen_t_numbers.add(t_number)
            employee_data = _build_employee_data(employee_column_map, row)

            if allowed_shop_ids is not None:
                existing_employee = employees_by_t_no.get(t_number)
                if existing_employee is None:
                    row_errors.append(f'Row {row_number}: Employee with T Number {t_number} was not found in the database.')
                    skipped += 1
                    continue
                if existing_employee.shop_id not in allowed_shop_ids:
                    row_errors.append(f'Row {row_number}: Employee {existing_employee.name} belongs to a shop outside your assigned scope.')
                    skipped += 1
                    continue
                employee = existing_employee
            else:
                if t_number and t_number in employees_by_t_no:
                    employee = employees_by_t_no[t_number]
                else:
                    employee = _resolve_employee(employee_data)
                    if t_number:
                        employees_by_t_no[t_number] = employee

            for training_name, columns in training_groups.items():
                training_program = training_programs_map[training_name]
                _, record_values = _parse_training_record(employee_data, training_name, columns, employee_column_map, row)
                
                # Check cache for existing combination
                existing_et = existing_et_cache.get((t_number, training_name))
                if existing_et:
                    # Update fields on the existing record
                    existing_et.target = record_values['target']
                    existing_et.actual = record_values['actual']
                    existing_et.status = record_values['status']
                    existing_et.completion_percentage = record_values['completion_percentage']
                    existing_et.is_assigned = record_values['is_assigned']
                    existing_et.due_date = record_values['due_date']
                    existing_et.completion_date = record_values['completion_date']
                    existing_et.is_manual = False
                    existing_et.upload_batch = batch
                    updates.append(existing_et)
                else:
                    # Create a new record
                    new_et = EmployeeTraining(
                        employee=employee,
                        training=training_program,
                        target=record_values['target'],
                        actual=record_values['actual'],
                        status=record_values['status'],
                        completion_percentage=record_values['completion_percentage'],
                        is_assigned=record_values['is_assigned'],
                        due_date=record_values['due_date'],
                        completion_date=record_values['completion_date'],
                        is_manual=False,
                        upload_batch=batch
                    )
                    creates.append(new_et)

            processed += 1

        # Perform bulk operations
        if creates:
            EmployeeTraining.objects.bulk_create(creates, batch_size=1000)
        if updates:
            EmployeeTraining.objects.bulk_update(
                updates,
                ['target', 'actual', 'status', 'completion_percentage', 'is_assigned', 'due_date', 'completion_date', 'is_manual', 'upload_batch'],
                batch_size=1000
            )

    if processed == 0 and skipped > 0:
        batch.status = UploadBatch.STATUS_FAILED
        batch.remarks = f'No valid rows processed. {skipped} invalid rows found.'
        batch.save()
        return {'processed': 0, 'skipped': skipped, 'errors': row_errors}

    summary_parts = [f'Processed {processed} records.']
    if skipped > 0:
        summary_parts.append(f'Skipped {skipped} invalid rows.')
    if row_errors:
        summary_parts.append('First errors: ' + '; '.join(row_errors[:5]))
    batch.status = UploadBatch.STATUS_COMPLETED
    batch.processed_at = dj_timezone.now()
    batch.remarks = ' '.join(summary_parts)
    batch.save()
    return {'processed': processed, 'skipped': skipped, 'errors': row_errors}


def reprocess_upload_batch(batch: UploadBatch):
    if not batch.uploaded_files.exists():
        raise ValueError('No uploaded file is available for reprocessing.')
    EmployeeTraining.objects.filter(upload_batch=batch).delete()
    latest_file = batch.uploaded_files.order_by('-uploaded_at').first()
    if not latest_file:
        raise ValueError('No upload file found for this batch.')
    batch.status = UploadBatch.STATUS_PROCESSING
    batch.remarks = ''
    batch.save()
    apply_upload(latest_file.file.path, batch)
    return batch


def _sanitize_sheet_name(sheet_name):
    sanitized = str(sheet_name or 'Sheet')[:31]
    return sanitized.replace('/', ' ').replace('\\', ' ').replace('*', ' ').replace('[', ' ').replace(']', ' ')


def export_dataframe_to_excel(df):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Report')
    output.seek(0)
    return output


def export_dataframes_to_excel(sheets):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        for sheet_name, df in sheets.items():
            df.to_excel(writer, index=False, sheet_name=_sanitize_sheet_name(sheet_name))
    output.seek(0)
    return output


def export_dataframe_to_pdf(df, title='Report'):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter)
    styles = getSampleStyleSheet()
    elements = [Paragraph(title, styles['Heading2']), Spacer(1, 12)]

    if df.empty:
        if df.columns.any():
            header = list(df.columns)
            row = ['No data available'] + [''] * (len(header) - 1)
        else:
            header = ['Message']
            row = ['No data available']
        data = [header, row]
    else:
        data = [list(df.columns)] + df.fillna('').astype(str).values.tolist()

    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0d6efd')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.grey),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
    ]))
    elements.append(table)
    doc.build(elements)
    buffer.seek(0)
    return buffer


def generate_no_data_pdf():
    from reportlab.lib.pagesizes import letter
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib import colors
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'DocTitleNoData',
        parent=styles['Heading1'],
        fontName='Helvetica-Bold',
        fontSize=20,
        textColor=colors.HexColor('#002C5B'),
        spaceAfter=15
    )
    body_style = ParagraphStyle(
        'BodyNoData',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=12,
        textColor=colors.HexColor('#333333'),
        spaceAfter=12
    )
    elements = [
        Paragraph("Tata Motors TNI Executive Summary Report", title_style),
        Spacer(1, 20),
        Paragraph("No data available. Please upload a TNI data batch.", body_style),
    ]
    doc.build(elements)
    buffer.seek(0)
    return buffer


def _get_report_eligible_batches():
    return UploadBatch.objects.filter(
        Q(approval_status='Approved') |
        Q(status=UploadBatch.STATUS_COMPLETED, approval_status__in=['Pending', ''])
    ).distinct()


def get_report_data(batch=None, training=None, psa=None, employee=None, status=None, upload_year=None, grade=None, allowed_shops=None, shop=None):
    from .models import Employee, PSA, TrainingProgram, EmployeeTraining

    eligible_batches = _get_report_eligible_batches()
    records = EmployeeTraining.objects.filter(upload_batch__in=eligible_batches).select_related('employee', 'training', 'upload_batch')

    if allowed_shops is not None:
        records = records.filter(employee__shop__in=allowed_shops)

    if batch is not None:
        batch_id = batch.pk if hasattr(batch, 'pk') else batch
        if batch_id not in (None, ''):
            records = records.filter(upload_batch_id=batch_id)
    if training is not None:
        training_id = training.pk if hasattr(training, 'pk') else training
        if training_id not in (None, ''):
            records = records.filter(training_id=training_id)
    if psa is not None:
        psa_id = psa.pk if hasattr(psa, 'pk') else psa
        if psa_id not in (None, ''):
            records = records.filter(employee__psa_id=psa_id)
    if employee is not None:
        employee_id = employee.pk if hasattr(employee, 'pk') else employee
        if employee_id not in (None, ''):
            records = records.filter(employee_id=employee_id)
    if shop is not None:
        shop_id = shop.pk if hasattr(shop, 'pk') else shop
        if shop_id not in (None, ''):
            records = records.filter(employee__shop_id=shop_id)
    if upload_year:
        records = records.filter(upload_batch__upload_year=upload_year)
    if grade:
        records = records.filter(employee__grade_band=grade)
    if status:
        if status == 'Completed':
            records = records.filter(status='Completed')
        elif status == 'Pending':
            records = records.filter(status='Pending')
        elif status == 'Not Assigned':
            records = records.filter(Q(status__in=['Not Started', 'Flagged']) | Q(status=''))

    employee_ids = records.values_list('employee_id', flat=True).distinct()
    employees = Employee.objects.filter(pk__in=employee_ids).distinct()
    psas = PSA.objects.filter(employee__in=employees).distinct()
    trainings = TrainingProgram.objects.filter(employee_trainings__in=records, is_active=True).distinct()

    total_employees = employees.count()
    total_psa = psas.count()
    total_trainings = trainings.count()
    completed_trainings = records.filter(status='Completed').count()
    pending_trainings = records.filter(status__in=['Pending', 'Overdue']).count()

    psa_list = []
    for psa_obj in psas:
        related_records = records.filter(employee__psa=psa_obj)
        emp_count = related_records.values_list('employee_id', flat=True).distinct().count()
        completed = related_records.filter(status='Completed').count()
        total = related_records.count()
        pending = total - completed
        pct = round((completed / total) * 100, 2) if total > 0 else 0.0
        psa_list.append({
            'name': psa_obj.name,
            'employee_count': emp_count,
            'completed': completed,
            'pending': pending,
            'completion_rate': f"{pct}%",
            'completion_pct': pct
        })

    training_list = []
    for training_obj in trainings:
        related_records = records.filter(training=training_obj)
        completed = related_records.filter(status='Completed').count()
        total = related_records.count()
        pending = total - completed
        pct = round((completed / total) * 100, 2) if total > 0 else 0.0
        training_list.append({
            'name': training_obj.name,
            'completed': completed,
            'pending': pending,
            'completion_pct': pct
        })

    return {
        'total_employees': total_employees,
        'total_psa': total_psa,
        'total_trainings': total_trainings,
        'completed_trainings': completed_trainings,
        'pending_trainings': pending_trainings,
        'psa_analysis': psa_list,
        'training_analysis': training_list
    }


def get_report_filter_options(allowed_shops=None):
    """Return database-backed filter options for the report list view."""
    employee_qs = Employee.objects.select_related('psa', 'shop').order_by('name')
    if allowed_shops is not None and allowed_shops.exists():
        employee_qs = employee_qs.filter(shop__in=allowed_shops)

    eligible_batches = _get_report_eligible_batches()
    batches = eligible_batches.order_by('-created_at')
    if allowed_shops is not None and allowed_shops.exists():
        batches = batches.filter(
            Q(training_records__employee__shop__in=allowed_shops)
            | Q(attendance_records__employee__shop__in=allowed_shops)
            | Q(trainingassignment__assigned_employee__shop__in=allowed_shops)
            | Q(trainingassignment__assigned_shop__in=allowed_shops)
        ).distinct()

    trainings = TrainingProgram.objects.filter(is_active=True).order_by('name')
    if allowed_shops is not None and allowed_shops.exists():
        trainings = trainings.filter(
            Q(employee_trainings__employee__shop__in=allowed_shops)
            | Q(attendance_records__employee__shop__in=allowed_shops)
            | Q(assignments__assigned_employee__shop__in=allowed_shops)
            | Q(assignments__assigned_shop__in=allowed_shops)
        ).distinct()

    psas = PSA.objects.filter(employee__in=employee_qs).distinct().order_by('name')
    grades = list(
        employee_qs.exclude(grade_band__isnull=True)
        .exclude(grade_band='')
        .values_list('grade_band', flat=True)
        .distinct()
        .order_by('grade_band')
    )
    employees = list(employee_qs)

    statuses = set()
    statuses.update(EmployeeTraining.objects.filter(upload_batch__in=eligible_batches).values_list('status', flat=True).exclude(status__isnull=True))
    statuses.update(TrainingAssignment.objects.filter(batch__in=eligible_batches).values_list('status', flat=True).exclude(status__isnull=True))
    statuses.update(Attendance.objects.filter(upload_batch__in=eligible_batches).values_list('attendance_status', flat=True).exclude(attendance_status__isnull=True))
    status_choices = sorted(statuses)

    upload_years = sorted(
        set(
            eligible_batches.filter(upload_year__isnull=False).values_list('upload_year', flat=True)
        ),
        reverse=True,
    )
    upload_year_options = [(year, UploadBatch(upload_year=year).get_financial_year()) for year in upload_years]

    return {
        'batches': list(batches.distinct()),
        'upload_years': upload_year_options,
        'trainings': list(trainings.distinct()),
        'psas': list(psas),
        'grades': grades,
        'employees': employees,
        'status_choices': status_choices,
    }


def normalize_report_filters(filters=None):
    normalized = {}
    if not filters:
        return normalized

    for key in ('batch', 'upload_year', 'training', 'psa', 'grade', 'employee', 'status', 'report_type', 'shop'):
        value = filters.get(key)
        if value in (None, '', [], ()):
            continue
        if key in ('batch', 'training', 'psa', 'employee', 'shop'):
            if hasattr(value, 'pk'):
                normalized[key] = value.pk
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                normalized[key] = int(value)
            elif isinstance(value, str) and value.isdigit():
                normalized[key] = int(value)
            else:
                normalized[key] = value
        elif key == 'upload_year':
            if hasattr(value, 'pk'):
                normalized[key] = value.pk
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                normalized[key] = int(value)
            elif isinstance(value, str) and value.isdigit():
                normalized[key] = int(value)
        else:
            normalized[key] = str(value)

    return normalized


def _apply_employee_training_filters(queryset, filters, allowed_shops=None):
    eligible_batches = _get_report_eligible_batches()
    queryset = queryset.filter(upload_batch__in=eligible_batches)
    if allowed_shops is not None:
        queryset = queryset.filter(employee__shop__in=allowed_shops)
    if filters.get('batch') is not None:
        queryset = queryset.filter(upload_batch_id=filters['batch'])
    if filters.get('upload_year') is not None:
        queryset = queryset.filter(upload_batch__upload_year=filters['upload_year'])
    if filters.get('training') is not None:
        queryset = queryset.filter(training_id=filters['training'])
    if filters.get('psa') is not None:
        queryset = queryset.filter(employee__psa_id=filters['psa'])
    if filters.get('employee') is not None:
        queryset = queryset.filter(employee_id=filters['employee'])
    if filters.get('grade') is not None:
        queryset = queryset.filter(employee__grade_band=filters['grade'])
    if filters.get('status') is not None:
        queryset = queryset.filter(status=filters['status'])
    return queryset


def _apply_attendance_filters(queryset, filters, allowed_shops=None):
    eligible_batches = _get_report_eligible_batches()
    queryset = queryset.filter(upload_batch__in=eligible_batches)
    if allowed_shops is not None:
        queryset = queryset.filter(employee__shop__in=allowed_shops)
    if filters.get('batch') is not None:
        queryset = queryset.filter(upload_batch_id=filters['batch'])
    if filters.get('upload_year') is not None:
        queryset = queryset.filter(upload_batch__upload_year=filters['upload_year'])
    if filters.get('training') is not None:
        queryset = queryset.filter(training_id=filters['training'])
    if filters.get('psa') is not None:
        queryset = queryset.filter(employee__psa_id=filters['psa'])
    if filters.get('employee') is not None:
        queryset = queryset.filter(employee_id=filters['employee'])
    if filters.get('grade') is not None:
        queryset = queryset.filter(employee__grade_band=filters['grade'])
    if filters.get('status') is not None:
        queryset = queryset.filter(attendance_status=filters['status'])
    return queryset


def _apply_assignment_filters(queryset, filters, allowed_shops=None):
    eligible_batches = _get_report_eligible_batches()
    queryset = queryset.filter(batch__in=eligible_batches)
    if allowed_shops is not None:
        queryset = queryset.filter(Q(assigned_shop__in=allowed_shops) | Q(assigned_shop__isnull=True))
    if filters.get('batch') is not None:
        queryset = queryset.filter(batch_id=filters['batch'])
    if filters.get('upload_year') is not None:
        queryset = queryset.filter(batch__upload_year=filters['upload_year'])
    if filters.get('training') is not None:
        queryset = queryset.filter(training_id=filters['training'])
    if filters.get('psa') is not None:
        queryset = queryset.filter(Q(assigned_psa_id=filters['psa']) | Q(assigned_employee__psa_id=filters['psa']))
    if filters.get('employee') is not None:
        queryset = queryset.filter(assigned_employee_id=filters['employee'])
    if filters.get('grade') is not None:
        queryset = queryset.filter(Q(assigned_grade_band=filters['grade']) | Q(assigned_employee__grade_band=filters['grade']))
    if filters.get('status') is not None:
        queryset = queryset.filter(status=filters['status'])
    return queryset


def build_report_payload(report_type='Summary', filters=None, allowed_shops=None):
    normalized_filters = normalize_report_filters(filters)
    report_type = (report_type or 'Summary').strip() or 'Summary'
    filters = normalized_filters

    if report_type == 'Attendance':
        queryset = _apply_attendance_filters(
            Attendance.objects.select_related('employee', 'training', 'upload_batch').order_by('-training_date', 'employee__name'),
            filters,
            allowed_shops=allowed_shops,
        )
        rows = []
        for item in queryset:
            rows.append({
                'Employee': item.employee.name if item.employee else '',
                'Employee ID': item.employee.employee_id if item.employee else '',
                'Training': item.training.name if item.training else '',
                'Training Date': item.training_date,
                'Attendance Status': item.attendance_status,
                'Batch': item.upload_batch.title if item.upload_batch else '',
                'Remarks': item.remarks,
            })
        title = 'Attendance Report'
        description = 'Attendance records generated from the selected filters.'
        record_count = len(rows)
    elif report_type == 'Assignment':
        queryset = _apply_assignment_filters(
            TrainingAssignment.objects.select_related('training', 'batch', 'assigned_employee', 'assigned_psa').order_by('-created_at'),
            filters,
            allowed_shops=allowed_shops,
        )
        rows = []
        for item in queryset:
            rows.append({
                'Training': item.training.name if item.training else '',
                'Assignment Type': item.assignment_type,
                'Employee': item.assigned_employee.name if item.assigned_employee else '',
                'PSA': item.assigned_psa.name if item.assigned_psa else '',
                'Grade': item.assigned_grade_band,
                'Status': item.status,
                'Batch': item.batch.title if item.batch else '',
                'Assigned Date': item.assigned_date,
            })
        title = 'Assignment Report'
        description = 'Training assignment records generated from the selected filters.'
        record_count = len(rows)
    elif report_type == 'Employee':
        base_queryset = _apply_employee_training_filters(
            EmployeeTraining.objects.select_related('employee', 'training', 'upload_batch').order_by('employee__name', 'training__name'),
            filters,
            allowed_shops=allowed_shops,
        )
        employees = Employee.objects.filter(training_records__in=base_queryset).distinct().order_by('name')
        rows = []
        for employee in employees:
            related_records = base_queryset.filter(employee=employee)
            rows.append({
                'Employee': employee.name,
                'Employee ID': employee.employee_id or '',
                'T Number': employee.t_number or '',
                'PSA': employee.psa.name if employee.psa else '',
                'Grade': employee.grade_band or '',
                'Records': related_records.count(),
                'Completed': related_records.filter(status='Completed').count(),
                'Pending': related_records.filter(status__in=['Pending', 'Overdue']).count(),
            })
        title = 'Employee Report'
        description = 'Employee training records generated from the selected filters.'
        record_count = len(rows)
    elif report_type == 'Training':
        base_queryset = _apply_employee_training_filters(
            EmployeeTraining.objects.select_related('employee', 'training', 'upload_batch').order_by('training__name'),
            filters,
            allowed_shops=allowed_shops,
        )
        trainings = TrainingProgram.objects.filter(employee_trainings__in=base_queryset).distinct().order_by('name')
        rows = []
        for training in trainings:
            related_records = base_queryset.filter(training=training)
            rows.append({
                'Training': training.name,
                'Category': training.category,
                'Records': related_records.count(),
                'Completed': related_records.filter(status='Completed').count(),
                'Pending': related_records.filter(status__in=['Pending', 'Overdue']).count(),
            })
        title = 'Training Report'
        description = 'Training records generated from the selected filters.'
        record_count = len(rows)
    else:
        queryset = _apply_employee_training_filters(
            EmployeeTraining.objects.select_related('employee', 'training', 'upload_batch').order_by('employee__name', 'training__name'),
            filters,
            allowed_shops=allowed_shops,
        )
        rows = [{
            'Metric': 'Total Records',
            'Value': queryset.count(),
        }, {
            'Metric': 'Employees',
            'Value': queryset.values('employee_id').distinct().count(),
        }, {
            'Metric': 'Trainings',
            'Value': queryset.values('training_id').distinct().count(),
        }, {
            'Metric': 'Completed',
            'Value': queryset.filter(status='Completed').count(),
        }, {
            'Metric': 'Pending',
            'Value': queryset.filter(status__in=['Pending', 'Overdue']).count(),
        }]
        title = 'Summary Report'
        description = 'Summary metrics generated from the selected filters.'
        record_count = queryset.count()

    return {
        'report_type': report_type,
        'title': title,
        'description': description,
        'rows': rows,
        'record_count': record_count,
        'filters': filters,
    }


def _to_table_rows(rows):
    if not rows:
        return [], []
    headers = list(rows[0].keys())
    values = []
    for row in rows:
        values.append([row.get(header, '') for header in headers])
    return headers, values


def _export_rows_to_excel(rows, title='Report'):
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Report'
    if not rows:
        sheet['A1'] = 'No records found for the selected filters.'
        buffer = io.BytesIO()
        workbook.save(buffer)
        buffer.seek(0)
        return buffer

    headers, values = _to_table_rows(rows)
    for col_idx, header in enumerate(headers, start=1):
        sheet.cell(row=1, column=col_idx, value=header)
    for row_idx, row_values in enumerate(values, start=2):
        for col_idx, value in enumerate(row_values, start=1):
            sheet.cell(row=row_idx, column=col_idx, value=value)

    for column in sheet.columns:
        max_length = 0
        for cell in column:
            if cell.value is not None:
                max_length = max(max_length, len(str(cell.value)))
        sheet.column_dimensions[column[0].column_letter].width = min(max_length + 2, 40)

    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer


def _export_rows_to_pdf(rows, title='Report', filters=None):
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, Spacer

    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=letter, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle('ReportTitle', parent=styles['Heading1'], fontName='Helvetica-Bold', fontSize=16, textColor=colors.HexColor('#002C5B'))
    body_style = ParagraphStyle('ReportBody', parent=styles['BodyText'], fontName='Helvetica', fontSize=10)
    elements = [Paragraph(title, title_style), Spacer(1, 8)]

    if filters:
        active_filters = ', '.join(f'{key}={value}' for key, value in sorted(filters.items()) if value not in (None, '', [], ()))
        elements.append(Paragraph(f'Filters: {active_filters or "None"}', body_style))
        elements.append(Spacer(1, 8))

    if not rows:
        elements.append(Paragraph('No records found for the selected filters.', body_style))
        document.build(elements)
        buffer.seek(0)
        return buffer

    headers, values = _to_table_rows(rows)
    table_data = [headers] + values
    table = Table(table_data, repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#002C5B')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.grey),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.whitesmoke, colors.white]),
    ]))
    elements.append(table)
    document.build(elements)
    buffer.seek(0)
    return buffer


def _export_rows_to_file(rows, export_format='PDF', title='Report', filters=None):
    if export_format == 'PDF':
        return _export_rows_to_pdf(rows, title=title, filters=filters)
    elif export_format == 'CSV':
        import csv
        import io
        output = io.BytesIO()
        s_io = io.StringIO()
        writer = csv.writer(s_io)
        if rows:
            writer.writerow(rows[0].keys())
            for r in rows:
                writer.writerow(r.values())
        output.write(s_io.getvalue().encode('utf-8'))
        output.seek(0)
        return output
    return _export_rows_to_excel(rows, title=title)


def generate_chart_images(data):
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except Exception:
        return {
            'pie_chart': None,
            'psa_chart': None,
            'training_chart': None,
        }
    
    # 1. Training Status Distribution Pie Chart (Completed vs Pending)
    completed = data['completed_trainings']
    pending = data['pending_trainings']
    
    fig, ax = plt.subplots(figsize=(5, 4.5))
    if completed == 0 and pending == 0:
        ax.text(0.5, 0.5, 'No Data Available', ha='center', va='center', fontsize=12, color='gray')
        ax.axis('off')
    else:
        labels = ['Completed', 'Pending']
        sizes = [completed, pending]
        colors_pie = ['#2ec4b6', '#ff9f1c']
        ax.pie(sizes, labels=labels, autopct='%1.1f%%', startangle=90, colors=colors_pie,
               textprops={'fontsize': 10, 'weight': 'bold'})
        ax.axis('equal')
    ax.set_title('Training Status Distribution\n(Completed vs Pending)', fontsize=12, fontweight='bold', pad=15)
    plt.tight_layout()
    pie_buf = io.BytesIO()
    plt.savefig(pie_buf, format='png', dpi=300)
    plt.close(fig)
    pie_buf.seek(0)
    
    # 2. PSA Distribution Chart (Employee count by PSA)
    psa_analysis = data['psa_analysis']
    fig, ax = plt.subplots(figsize=(6, 4.5))
    if not psa_analysis:
        ax.text(0.5, 0.5, 'No Data Available', ha='center', va='center', fontsize=12, color='gray')
        ax.axis('off')
    else:
        names = [p['name'] for p in psa_analysis]
        counts = [p['employee_count'] for p in psa_analysis]
        bars = ax.bar(names, counts, color='#0d6efd', width=0.4)
        ax.set_ylabel('Employee Count', fontweight='bold')
        ax.set_xticks(range(len(names)))
        ax.set_xticklabels(names, rotation=25, ha='right', fontsize=9)
        # Add labels on top of bars
        for bar in bars:
            height = bar.get_height()
            ax.annotate(f'{height}',
                        xy=(bar.get_x() + bar.get_width() / 2, height),
                        xytext=(0, 3),
                        textcoords="offset points",
                        ha='center', va='bottom', fontsize=9)
    ax.set_title('PSA Distribution\n(Employee Count by PSA)', fontsize=12, fontweight='bold', pad=15)
    plt.tight_layout()
    psa_buf = io.BytesIO()
    plt.savefig(psa_buf, format='png', dpi=300)
    plt.close(fig)
    psa_buf.seek(0)
    
    # 3. Training Completion Chart (Top training statistics)
    training_analysis = data['training_analysis']
    fig, ax = plt.subplots(figsize=(7, 4.5))
    if not training_analysis:
        ax.text(0.5, 0.5, 'No Data Available', ha='center', va='center', fontsize=12, color='gray')
        ax.axis('off')
    else:
        # Sort by completion_pct descending, take top 10
        sorted_trainings = sorted(training_analysis, key=lambda x: x['completion_pct'], reverse=True)[:10]
        names = [t['name'] for t in sorted_trainings]
        pcts = [t['completion_pct'] for t in sorted_trainings]
        wrapped_names = [n[:22] + '...' if len(n) > 22 else n for n in names]
        
        bars = ax.barh(wrapped_names, pcts, color='#20c997', height=0.45)
        ax.set_xlabel('Completion Percentage (%)', fontweight='bold')
        ax.set_xlim(0, 105)
        ax.invert_yaxis()  # top training at top
        for bar in bars:
            width = bar.get_width()
            ax.annotate(f'{width}%',
                        xy=(width, bar.get_y() + bar.get_height() / 2),
                        xytext=(3, 0),
                        textcoords="offset points",
                        ha='left', va='center', fontsize=9)
    ax.set_title('Training Completion Chart\n(Top Training Programs)', fontsize=12, fontweight='bold', pad=15)
    plt.tight_layout()
    training_buf = io.BytesIO()
    plt.savefig(training_buf, format='png', dpi=300)
    plt.close(fig)
    training_buf.seek(0)
    
    return {
        'pie_chart': pie_buf,
        'psa_chart': psa_buf,
        'training_chart': training_buf
    }


def generate_pdf_report_bytes(data):
    if not data or data.get('total_employees', 0) == 0:
        return generate_no_data_pdf()
        
    from reportlab.lib.pagesizes import letter
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image, PageBreak
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40)
    styles = getSampleStyleSheet()
    
    title_style = ParagraphStyle(
        'DocTitle',
        parent=styles['Heading1'],
        fontName='Helvetica-Bold',
        fontSize=20,
        textColor=colors.HexColor('#002C5B'),
        spaceAfter=12
    )
    section_style = ParagraphStyle(
        'DocSection',
        parent=styles['Heading2'],
        fontName='Helvetica-Bold',
        fontSize=14,
        textColor=colors.HexColor('#002C5B'),
        spaceBefore=15,
        spaceAfter=10
    )
    normal_style = ParagraphStyle(
        'DocNormal',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=10,
        spaceAfter=6
    )
    th_style = ParagraphStyle(
        'TableHeader',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=10,
        textColor=colors.white
    )
    td_style = ParagraphStyle(
        'TableCell',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=9
    )
    
    elements = []
    
    elements.append(Paragraph("TATA MOTORS TNI REPORT", title_style))
    elements.append(Paragraph("Executive Dashboard Summary & Performance Analytics", normal_style))
    elements.append(Spacer(1, 10))
    
    elements.append(Paragraph("Dashboard Summary", section_style))
    
    summary_data = [
        [Paragraph("Metric", th_style), Paragraph("Value", th_style)],
        [Paragraph("Total Employees", td_style), Paragraph(str(data['total_employees']), td_style)],
        [Paragraph("Total PSA", td_style), Paragraph(str(data['total_psa']), td_style)],
        [Paragraph("Total Trainings", td_style), Paragraph(str(data['total_trainings']), td_style)],
        [Paragraph("Completed Trainings", td_style), Paragraph(str(data['completed_trainings']), td_style)],
        [Paragraph("Pending Trainings", td_style), Paragraph(str(data['pending_trainings']), td_style)],
    ]
    t_summary = Table(summary_data, colWidths=[200, 100])
    t_summary.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#002C5B')),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CCCCCC')),
        ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#F8F9FA')),
    ]))
    elements.append(t_summary)
    elements.append(Spacer(1, 15))
    
    charts = generate_chart_images(data)
    if charts.get('pie_chart'):
        img_pie = Image(charts['pie_chart'], width=280, height=252)
        elements.append(img_pie)
    else:
        elements.append(Paragraph("Chart unavailable in the current environment.", normal_style))
    
    elements.append(PageBreak())
    elements.append(Paragraph("PSA Analysis", section_style))
    
    psa_headers = [
        Paragraph("PSA Name", th_style),
        Paragraph("Employee Count", th_style),
        Paragraph("Completed Trainings", th_style),
        Paragraph("Pending Trainings", th_style),
        Paragraph("Completion Rate", th_style)
    ]
    psa_table_rows = [psa_headers]
    for p in data['psa_analysis']:
        psa_table_rows.append([
            Paragraph(p['name'], td_style),
            Paragraph(str(p['employee_count']), td_style),
            Paragraph(str(p['completed']), td_style),
            Paragraph(str(p['pending']), td_style),
            Paragraph(p['completion_rate'], td_style)
        ])
    t_psa = Table(psa_table_rows, colWidths=[150, 90, 100, 100, 90])
    t_psa.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#002C5B')),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CCCCCC')),
        ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#F8F9FA')),
    ]))
    elements.append(t_psa)
    elements.append(Spacer(1, 15))
    
    if charts.get('psa_chart'):
        img_psa = Image(charts['psa_chart'], width=330, height=247.5)
        elements.append(img_psa)
    else:
        elements.append(Paragraph("Chart unavailable in the current environment.", normal_style))
    
    elements.append(PageBreak())
    elements.append(Paragraph("Training Analysis", section_style))
    
    t_headers = [
        Paragraph("Training Name", th_style),
        Paragraph("Completed Count", th_style),
        Paragraph("Pending Count", th_style),
        Paragraph("Completion Rate", th_style)
    ]
    t_table_rows = [t_headers]
    for t in data['training_analysis']:
        t_table_rows.append([
            Paragraph(t['name'], td_style),
            Paragraph(str(t['completed']), td_style),
            Paragraph(str(t['pending']), td_style),
            Paragraph(f"{t['completion_pct']}%", td_style)
        ])
    t_training = Table(t_table_rows, colWidths=[220, 100, 100, 110])
    t_training.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#002C5B')),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CCCCCC')),
        ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#F8F9FA')),
    ]))
    elements.append(t_training)
    elements.append(Spacer(1, 15))
    
    if charts.get('training_chart'):
        img_training = Image(charts['training_chart'], width=350, height=225)
        elements.append(img_training)
    else:
        elements.append(Paragraph("Chart unavailable in the current environment.", normal_style))
    
    doc.build(elements)
    buffer.seek(0)
    return buffer


def generate_excel_report_bytes(data):
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.drawing.image import Image as OpenpyxlImage
    
    wb = Workbook()
    
    if not data or data.get('total_employees', 0) == 0:
        ws = wb.active
        ws.title = "No Data"
        ws['A1'] = "No data available. Please upload a TNI data batch."
        ws['A1'].font = Font(name='Calibri', size=14, bold=True, color='FF0000')
        buffer = io.BytesIO()
        wb.save(buffer)
        buffer.seek(0)
        return buffer
        
    title_font = Font(name='Calibri', size=16, bold=True, color='FFFFFF')
    header_font = Font(name='Calibri', size=11, bold=True, color='FFFFFF')
    bold_font = Font(name='Calibri', size=11, bold=True)
    regular_font = Font(name='Calibri', size=11)
    
    title_fill = PatternFill(start_color='002C5B', end_color='002C5B', fill_type='solid')
    header_fill = PatternFill(start_color='1F4E79', end_color='1F4E79', fill_type='solid')
    zebra_fill = PatternFill(start_color='F2F4F7', end_color='F2F4F7', fill_type='solid')
    
    thin_border = Border(
        left=Side(style='thin', color='CCCCCC'),
        right=Side(style='thin', color='CCCCCC'),
        top=Side(style='thin', color='CCCCCC'),
        bottom=Side(style='thin', color='CCCCCC')
    )
    
    align_left = Alignment(horizontal='left', vertical='center')
    align_center = Alignment(horizontal='center', vertical='center')
    align_right = Alignment(horizontal='right', vertical='center')
    
    charts = generate_chart_images(data)
    
    ws1 = wb.active
    ws1.title = "Dashboard Summary"
    ws1.views.sheetView[0].showGridLines = True
    
    ws1.merge_cells('A2:C2')
    ws1['A2'] = "TATA MOTORS TNI DASHBOARD SUMMARY"
    ws1['A2'].font = title_font
    ws1['A2'].fill = title_fill
    ws1['A2'].alignment = align_center
    ws1.row_dimensions[2].height = 40
    
    ws1['A4'] = "Metric"
    ws1['B4'] = "Value"
    for col in ('A4', 'B4'):
        ws1[col].font = header_font
        ws1[col].fill = header_fill
        ws1[col].alignment = align_left
        ws1[col].border = thin_border
    ws1.row_dimensions[4].height = 25
    
    summary_rows = [
        ("Total Employees", data['total_employees']),
        ("Total PSA", data['total_psa']),
        ("Total Trainings", data['total_trainings']),
        ("Completed Trainings", data['completed_trainings']),
        ("Pending Trainings", data['pending_trainings']),
    ]
    for idx, (metric, val) in enumerate(summary_rows, start=5):
        ws1.cell(row=idx, column=1, value=metric).font = bold_font
        ws1.cell(row=idx, column=1).border = thin_border
        ws1.cell(row=idx, column=1).alignment = align_left
        
        ws1.cell(row=idx, column=2, value=val).font = regular_font
        ws1.cell(row=idx, column=2).border = thin_border
        ws1.cell(row=idx, column=2).alignment = align_right
        
        if idx % 2 == 1:
            ws1.cell(row=idx, column=1).fill = zebra_fill
            ws1.cell(row=idx, column=2).fill = zebra_fill
            
        ws1.row_dimensions[idx].height = 20
        
    if charts.get('pie_chart'):
        img_pie = OpenpyxlImage(charts['pie_chart'])
        img_pie.width = 380
        img_pie.height = 342
        ws1.add_image(img_pie, 'E4')
    
    ws1.column_dimensions['A'].width = 25
    ws1.column_dimensions['B'].width = 15
    
    ws2 = wb.create_sheet("PSA Analysis")
    ws2.views.sheetView[0].showGridLines = True
    
    ws2.merge_cells('A2:E2')
    ws2['A2'] = "PSA ANALYSIS"
    ws2['A2'].font = title_font
    ws2['A2'].fill = title_fill
    ws2['A2'].alignment = align_center
    ws2.row_dimensions[2].height = 40
    
    psa_headers = ["PSA Name", "Employee Count", "Completed Trainings", "Pending Trainings", "Completion Rate"]
    for col_idx, text in enumerate(psa_headers, start=1):
        cell = ws2.cell(row=4, column=col_idx, value=text)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = thin_border
        cell.alignment = align_left if col_idx == 1 else align_right
    ws2.row_dimensions[4].height = 25
    
    for idx, p in enumerate(data['psa_analysis'], start=5):
        row_values = [p['name'], p['employee_count'], p['completed'], p['pending'], p['completion_rate']]
        for col_idx, val in enumerate(row_values, start=1):
            cell = ws2.cell(row=idx, column=col_idx, value=val)
            cell.font = regular_font
            cell.border = thin_border
            cell.alignment = align_left if col_idx == 1 else align_right
            if idx % 2 == 1:
                cell.fill = zebra_fill
        ws2.row_dimensions[idx].height = 20
        
    if charts.get('psa_chart'):
        img_psa = OpenpyxlImage(charts['psa_chart'])
        img_psa.width = 450
        img_psa.height = 338
        ws2.add_image(img_psa, 'G4')
    
    for col_letter, width in zip(('A', 'B', 'C', 'D', 'E'), (25, 18, 22, 22, 18)):
        ws2.column_dimensions[col_letter].width = width
        
    ws3 = wb.create_sheet("Training Analysis")
    ws3.views.sheetView[0].showGridLines = True
    
    ws3.merge_cells('A2:D2')
    ws3['A2'] = "TRAINING ANALYSIS"
    ws3['A2'].font = title_font
    ws3['A2'].fill = title_fill
    ws3['A2'].alignment = align_center
    ws3.row_dimensions[2].height = 40
    
    tr_headers = ["Training Name", "Completed Count", "Pending Count", "Completion Rate"]
    for col_idx, text in enumerate(tr_headers, start=1):
        cell = ws3.cell(row=4, column=col_idx, value=text)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = thin_border
        cell.alignment = align_left if col_idx == 1 else align_right
    ws3.row_dimensions[4].height = 25
    
    for idx, t in enumerate(data['training_analysis'], start=5):
        row_values = [t['name'], t['completed'], t['pending'], f"{t['completion_pct']}%"]
        for col_idx, val in enumerate(row_values, start=1):
            cell = ws3.cell(row=idx, column=col_idx, value=val)
            cell.font = regular_font
            cell.border = thin_border
            cell.alignment = align_left if col_idx == 1 else align_right
            if idx % 2 == 1:
                cell.fill = zebra_fill
        ws3.row_dimensions[idx].height = 20
        
    if charts.get('training_chart'):
        img_training = OpenpyxlImage(charts['training_chart'])
        img_training.width = 480
        img_training.height = 360
        ws3.add_image(img_training, 'F4')
    
    for col_letter, width in zip(('A', 'B', 'C', 'D'), (35, 18, 18, 18)):
        ws3.column_dimensions[col_letter].width = width
        
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


def generate_csv_report_bytes(data):
    if not data or data.get('total_employees', 0) == 0:
        output = io.BytesIO()
        output.write(b"No data available. Please upload a TNI data batch.")
        output.seek(0)
        return output
        
    output = io.StringIO()
    import csv
    writer = csv.writer(output)
    
    writer.writerow(["TATA MOTORS TNI - EXECUTIVE SUMMARY REPORT"])
    writer.writerow([])
    writer.writerow(["DASHBOARD SUMMARY"])
    writer.writerow(["Metric", "Value"])
    writer.writerow(["Total Employees", data['total_employees']])
    writer.writerow(["Total PSA", data['total_psa']])
    writer.writerow(["Total Trainings", data['total_trainings']])
    writer.writerow(["Completed Trainings", data['completed_trainings']])
    writer.writerow(["Pending Trainings", data['pending_trainings']])
    writer.writerow([])
    
    writer.writerow(["PSA ANALYSIS"])
    writer.writerow(["PSA Name", "Employee Count", "Completed Trainings", "Pending Trainings", "Completion Rate"])
    for p in data['psa_analysis']:
        writer.writerow([p['name'], p['employee_count'], p['completed'], p['pending'], p['completion_rate']])
    writer.writerow([])
    
    writer.writerow(["TRAINING ANALYSIS"])
    writer.writerow(["Training Name", "Completed Count", "Pending Count", "Completion Rate"])
    for t in data['training_analysis']:
        writer.writerow([t['name'], t['completed'], t['pending'], f"{t['completion_pct']}%"])
    
    content = output.getvalue().encode('utf-8')
    output_bytes = io.BytesIO(content)
    return output_bytes


def generate_report_file(report, filters=None, report_type=None, payload=None, allowed_shops=None):
    """Generate and save a live database report file for the requested format."""
    from django.core.files.base import ContentFile
    import traceback

    try:
        report_type = report_type or report.report_type or 'Summary'
        report_format = (report.export_format or 'PDF').upper()
        if report_format not in ('PDF', 'EXCEL', 'CSV'):
            raise ValueError(f'Unsupported report format: {report_format}')

        if payload is None:
            payload = build_report_payload(report_type, filters=filters, allowed_shops=allowed_shops)



        if report_format == 'PDF':
            content_io = _export_rows_to_file(payload['rows'], export_format='PDF', title=payload.get('title', 'Report'), filters=payload.get('filters', {}))
            extension = 'pdf'
        elif report_format == 'CSV':
            content_io = _export_rows_to_file(payload['rows'], export_format='CSV', title=payload.get('title', 'Report'), filters=payload.get('filters', {}))
            extension = 'csv'
        else:
            content_io = _export_rows_to_file(payload['rows'], export_format='Excel', title=payload.get('title', 'Report'), filters=payload.get('filters', {}))
            extension = 'xlsx'

        content = content_io.getvalue()
        filename = f"{(report_type or 'report').replace(' ', '_').lower()}_{report.pk}.{extension}"

        if report.file_path and report.file_path.name:
            try:
                report.file_path.delete(save=False)
            except Exception:
                pass

        report.file_path.save(filename, ContentFile(content), save=False)
        report.report_type = report_type
        report.export_format = 'Excel' if report_format == 'EXCEL' else ('CSV' if report_format == 'CSV' else report_format)
        report.title = report.title or payload.get('title', 'Report')
        report.description = report.description or payload.get('description', '')
        report.applied_filters = payload.get('filters', {}) or {}
        report.record_count = payload.get('record_count', 0)
        report.file_size = len(content)
        
        # Link foreign key filters for easy database querying
        if filters:
            if filters.get('employee'):
                report.employee_id = int(filters['employee'])
            if filters.get('shop'):
                report.shop_id = int(filters['shop'])
            if filters.get('training'):
                report.training_id = int(filters['training'])
                
        report.save()

    except Exception as e:
        print(f"[REPORT {report.pk}] ERROR generating report: {str(e)}")
        print(f"[REPORT {report.pk}] Full traceback:\n{traceback.format_exc()}")
        raise



def regenerate_all_reports():
    from .models import Report
    for report in Report.objects.all():
        try:
            generate_report_file(report)
        except Exception:
            continue


def generate_reports_for_batch(batch, user=None):
    """Automatically generate PDF, Excel, and CSV formats on batch upload/completion."""
    from .models import Report
    
    data = get_report_data()
    formats = [('PDF', 'pdf'), ('Excel', 'xlsx'), ('CSV', 'csv')]
    
    for label, ext in formats:
        try:
            report = Report.objects.create(
                report_type='Plant',
                export_format=label,
                title=f"TNI Dashboard Summary Report - {label}",
                generated_by=user,
            )
            generate_report_file(report)
        except Exception:
            continue
            
    return True



def process_attendance_upload_batch(batch, uploaded_file_obj):
    import pandas as pd
    from django.utils import timezone
    from .models import Employee, TrainingProgram, Attendance, EmployeeTraining
    from .views import sync_attendance_to_master_workbooks

    file_path = uploaded_file_obj.file.path
    if uploaded_file_obj.original_name.lower().endswith('.csv'):
        df = pd.read_csv(file_path)
    else:
        df = pd.read_excel(file_path)
        
    df = df.fillna('')
    
    def normalize_header(header):
        if header is None: return ''
        return str(header).strip().lower().replace('-', '_').replace(' ', '_')
        
    headers = {normalize_header(col): col for col in df.columns}
    def lookup(column): return headers.get(normalize_header(column))
    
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
        raise ValueError("Validation failed: " + " | ".join(validation_errors[:5]))
        
    def normalize_attendance_status(val):
        val = str(val).strip().lower()
        if val in ('present', 'completed', 'yes', 'true', '1'): return 'Completed'
        return 'Pending'

    processed = 0
    # cache training program lookups to avoid repeated DB get_or_create calls
    _training_cache = {}
    def _get_training(name):
        key = str(name or '').strip()
        if not key:
            return None
        if key in _training_cache:
            return _training_cache[key]
        obj, _ = TrainingProgram.objects.get_or_create(name=key, defaults={'is_active': True})
        _training_cache[key] = obj
        return obj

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
            
        training = _get_training(training_name)
        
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
        
        try:
            sync_attendance_to_master_workbooks(att_obj)
        except Exception:
            pass
        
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
    return processed
