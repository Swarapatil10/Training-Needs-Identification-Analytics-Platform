import re
from datetime import datetime, timedelta


def normalize_header(value):
    if value is None:
        return ''
    header = str(value).strip().lower()
    header = re.sub(r'[\s_\-]+', ' ', header)
    # remove punctuation except spaces and alphanumerics
    header = re.sub(r'[^a-z0-9\s]', '', header)
    return header


def parse_float(value):
    if value is None:
        return None
    text = str(value).strip()
    if text == '' or text.lower() in ('nan', 'nat'):
        return None
    try:
        return float(text.replace('%', '').strip())
    except (ValueError, TypeError):
        return None


def parse_date(value):
    if value is None:
        return None
    text = str(value).strip()
    if text == '' or text.lower() in ('nan', 'nat'):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, (int, float)):
        if 40000 <= value <= 60000:
            return datetime(1899, 12, 30) + timedelta(days=int(value))
        return None
    if text.isdigit():
        value_int = int(text)
        if 40000 <= value_int <= 60000:
            return datetime(1899, 12, 30) + timedelta(days=value_int)
    for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%m/%d/%Y'):
        try:
            return datetime.strptime(text, fmt).date()
        except (ValueError, TypeError):
            continue
    return None


def build_status(value):
    # Treat explicit blanks/NA as "Not Assigned"
    if value is None:
        return 'Not Assigned'
    text = str(value).strip().lower()
    if text == '' or text in ('nan', 'nat', 'none'):
        return 'Not Assigned'
    if text.startswith('completed') or text.startswith('complete') or 'completed' in text:
        return 'Completed'
    if text.startswith('overdue') or text.startswith('late') or 'overdue' in text or 'late' in text:
        return 'Overdue'
    if text.startswith('pending') or 'pending' in text or text == 'incomplete' or text == 'not started':
        return 'Pending'
    if text in ('done', 'yes', 'y', 'pass'):
        return 'Completed'
    if text in ('flagged', 'attention'):
        return 'Flagged'
    if text in ('not assigned', 'na', 'n/a', '-', 'nil'):
        return 'Not Assigned'
    return 'Pending'
