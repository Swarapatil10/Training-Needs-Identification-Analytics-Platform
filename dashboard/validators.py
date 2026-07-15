import os

from django.core.exceptions import ValidationError


def validate_tni_file_extension(value):
    ext = os.path.splitext(value.name)[1].lower()
    valid_extensions = ['.xlsx', '.csv']
    if ext not in valid_extensions:
        raise ValidationError('Unsupported file type. Only .xlsx and .csv files are allowed.')
