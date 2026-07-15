import re

from django import forms
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.forms import inlineformset_factory
from django.utils import timezone

from users.models import UserProfile
from .models import (
    Employee, EmployeeTraining, TrainingProgram, TrainingAssignment, 
    UploadedFile, Shop, SubShop, Attendance, Report, Department,
    CostCenter, PSA, FIC, Notification
)


class TNIUploadForm(forms.ModelForm):
    file = forms.FileField(
        label='Training upload file',
        validators=[FileExtensionValidator(['xlsx', 'csv'])],
        widget=forms.ClearableFileInput(attrs={'class': 'form-control'})
    )
    upload_year = forms.CharField(
        label='Upload Year (Financial Year Format)',
        initial=f"{timezone.now().year - 1}-{str(timezone.now().year)[-2:]}",
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g., 2025-26'}),
        help_text='Enter in format YYYY-YY (e.g., 2025-26)'
    )

    class Meta:
        model = UploadedFile
        fields = ['original_name', 'file', 'upload_year']
        widgets = {
            'original_name': forms.TextInput(attrs={
                'class': 'form-control', 
                'placeholder': 'Upload batch title'
            }),
        }
        labels = {
            'original_name': 'Batch Name',
        }

    def clean_upload_year(self):
        value = self.cleaned_data.get('upload_year', '').strip()
        if not value:
            raise ValidationError('Upload Year is required.')
        if '-' not in value:
            raise ValidationError('Upload Year must be in format YYYY-YY (e.g., 2025-26).')
        parts = value.split('-')
        if len(parts) != 2:
            raise ValidationError('Upload Year must be in format YYYY-YY (e.g., 2025-26).')
        try:
            start_year = int(parts[0])
            end_year_suffix = int(parts[1])
            if end_year_suffix != (start_year + 1) % 100:
                raise ValidationError('Upload Year format is invalid. End year should be start year + 1 (e.g., 2025-26).')
            if end_year_suffix < 50:
                numeric_year = 2000 + end_year_suffix
            else:
                numeric_year = 1900 + end_year_suffix
            return numeric_year
        except (ValueError, IndexError):
            raise ValidationError('Upload Year must be in format YYYY-YY with valid numbers.')


class AttendanceUploadForm(forms.Form):
    file = forms.FileField(
        label='Attendance upload file',
        validators=[FileExtensionValidator(['xlsx', 'csv'])],
        widget=forms.ClearableFileInput(attrs={'class': 'form-control'})
    )
    batch_name = forms.CharField(
        label='Batch Name',
        required=True,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Enter batch name'})
    )
    upload_year = forms.ChoiceField(
        label='Upload Year (Financial Year Format)',
        required=True,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    uploaded_by = forms.CharField(
        label='Uploaded By',
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'readonly': 'readonly'})
    )
    upload_date = forms.CharField(
        label='Upload Date',
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'readonly': 'readonly'})
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        choices = []
        for year in range(2000, 2042):
            prev_year = year - 1
            suffix = str(year)[-2:]
            fin_year = f"{prev_year}-{suffix}"
            choices.append((str(year), fin_year))
        self.fields['upload_year'].choices = choices
        current_year = timezone.now().year
        self.fields['upload_year'].initial = str(current_year)


class NotificationCreateForm(forms.Form):
    RECIPIENT_SCOPE_CHOICES = [
        ('all', 'All Users'),
        ('selected', 'Selected Users'),
        ('psa', 'Users filtered by PSA'),
    ]

    title = forms.CharField(
        label='Title',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Notification title'})
    )
    message = forms.CharField(
        label='Message',
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Enter notification text'})
    )
    notification_type = forms.ChoiceField(
        label='Type',
        choices=Notification.NotificationType.choices,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    priority = forms.ChoiceField(
        label='Priority',
        choices=Notification.Priority.choices,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    recipient_scope = forms.ChoiceField(
        label='Recipients',
        choices=RECIPIENT_SCOPE_CHOICES,
        initial='all',
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    recipients = forms.ModelMultipleChoiceField(
        label='Select Users',
        queryset=User.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs={'class': 'form-select', 'size': 6})
    )
    psa = forms.ModelChoiceField(
        label='Assigned PSA',
        queryset=PSA.objects.none(),
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    expires_at = forms.DateTimeField(
        label='Expires at',
        required=False,
        widget=forms.DateTimeInput(attrs={
            'type': 'datetime-local',
            'class': 'form-control',
        })
    )

    def __init__(self, *args, **kwargs):
        users = kwargs.pop('users', None)
        shop_heads = kwargs.pop('shop_heads', None)
        super().__init__(*args, **kwargs)
        if users is None:
            users = shop_heads if shop_heads is not None else User.objects.filter(is_active=True).order_by('username')
        if users is None:
            users = User.objects.filter(is_active=True).order_by('username')
        self.fields['recipients'].queryset = users
        self.fields['recipients'].label_from_instance = lambda obj: f"{obj.get_full_name() or obj.username} ({obj.username})"
        self.fields['psa'].queryset = PSA.objects.order_by('name')
        self.fields['psa'].empty_label = 'Select PSA'

    def clean(self):
        cleaned_data = super().clean()
        recipient_scope = cleaned_data.get('recipient_scope')
        recipients = cleaned_data.get('recipients')
        psa = cleaned_data.get('psa')

        if recipient_scope == 'selected' and not recipients:
            self.add_error('recipients', 'Please select at least one user.')
        if recipient_scope == 'psa' and not psa:
            self.add_error('psa', 'Please select a PSA to filter recipients.')

        expires_at = cleaned_data.get('expires_at')
        if expires_at and expires_at <= timezone.now():
            self.add_error('expires_at', 'Expiry must be set in the future.')

        return cleaned_data


class ShopForm(forms.ModelForm):
    assigned_user = forms.ModelChoiceField(
        queryset=User.objects.filter(is_active=True).order_by('username'),
        required=False,
        label='Assigned User',
        widget=forms.Select(attrs={'class': 'form-select'})
    )

    class Meta:
        model = Shop
        fields = ['name', 'shop_code', 'psa', 'description', 'status', 'assigned_user']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Shop Name'}),
            'shop_code': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. MP-001'}),
            'psa': forms.Select(attrs={'class': 'form-select'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Shop Description'}),
            'status': forms.Select(attrs={'class': 'form-select'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['assigned_user'].queryset = User.objects.filter(is_active=True).order_by('username')
        self.fields['assigned_user'].empty_label = 'Unassigned'
        self.fields['name'].help_text = 'Enter a unique shop name.'
        self.fields['shop_code'].help_text = 'Enter a unique shop code if available.'
        self.fields['status'].help_text = 'Inactive shops will not be available for new assignments or uploads.'

        if self.instance.pk:
            assigned_user = self.instance.assigned_users.first()
            if assigned_user:
                self.initial['assigned_user'] = assigned_user.pk

    def clean_name(self):
        name = (self.cleaned_data.get('name') or '').strip()
        if not name:
            raise ValidationError('Shop name is required.')
        if len(name) > 120:
            raise ValidationError('Shop name cannot exceed 120 characters.')
        if not re.fullmatch(r'[A-Za-z0-9\s\-_.&/()]+', name):
            raise ValidationError('Shop name contains invalid characters.')
        if Shop.objects.exclude(pk=self.instance.pk if self.instance.pk else None).filter(name__iexact=name).exists():
            raise ValidationError('A shop with this name already exists.')
        return name

    def clean_shop_code(self):
        shop_code = (self.cleaned_data.get('shop_code') or '').strip()
        if shop_code and len(shop_code) > 60:
            raise ValidationError('Shop code cannot exceed 60 characters.')
        if shop_code and not re.fullmatch(r'[A-Za-z0-9\-_.]+', shop_code):
            raise ValidationError('Shop code contains invalid characters.')
        if shop_code and Shop.objects.exclude(pk=self.instance.pk if self.instance.pk else None).filter(shop_code__iexact=shop_code).exists():
            raise ValidationError('A shop with this code already exists.')
        return shop_code

    def clean(self):
        cleaned_data = super().clean()
        status = cleaned_data.get('status')
        if status not in dict(Shop.STATUS_CHOICES):
            raise ValidationError('Please select a valid shop status.')
        return cleaned_data

    def save(self, commit=True):
        shop = super().save(commit=False)
        shop.is_active = shop.status == 'Active'
        if commit:
            shop.save()
            self.sync_assigned_user(shop)
        return shop

    def sync_assigned_user(self, shop):
        assigned_user = self.cleaned_data.get('assigned_user')
        if assigned_user:
            for profile in UserProfile.objects.filter(assigned_shops=shop).exclude(user=assigned_user):
                profile.assigned_shops.remove(shop)
            assigned_user.profile.assigned_shops.add(shop)
        else:
            for profile in UserProfile.objects.filter(assigned_shops=shop):
                profile.assigned_shops.remove(shop)


class SubShopForm(forms.ModelForm):
    class Meta:
        model = SubShop
        fields = ['shop', 'name', 'description']
        widgets = {
            'shop': forms.Select(attrs={'class': 'form-select'}),
            'name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'SubShop Name'
            }),
            'description': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'SubShop Description'
            }),
        }


class EmployeeForm(forms.ModelForm):
    class Meta:
        model = Employee
        fields = [
            'employee_id',
            't_number',
            'name',
            'mobile_number',
            'email',
            'shop',
            'cost_center',
            'grade_band',
            'psa',
            'fic',
            'department',
            'designation',
            'employment_status',
            'date_joined',
        ]
        widgets = {
            'employee_id': forms.TextInput(attrs={'class': 'form-control'}),
            't_number': forms.TextInput(attrs={'class': 'form-control'}),
            'name': forms.TextInput(attrs={'class': 'form-control'}),
            'mobile_number': forms.TextInput(attrs={'class': 'form-control', 'type': 'tel'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'shop': forms.Select(attrs={'class': 'form-select'}),
            'cost_center': forms.Select(attrs={'class': 'form-select'}),
            'grade_band': forms.TextInput(attrs={'class': 'form-control'}),
            'psa': forms.Select(attrs={'class': 'form-select'}),
            'fic': forms.Select(attrs={'class': 'form-select'}),
            'department': forms.Select(attrs={'class': 'form-select'}),
            'designation': forms.TextInput(attrs={'class': 'form-control'}),
            'employment_status': forms.TextInput(attrs={'class': 'form-control'}),
            'date_joined': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name in ['shop', 'employment_status']:
            if field_name in self.fields:
                self.fields[field_name].required = False

        for field_name in ['employee_id', 'name']:
            if field_name in self.fields:
                current_value = getattr(self.instance, field_name, None)
                self.fields[field_name].required = not bool(current_value) and not self.instance.pk

    def clean_t_number(self):
        val = self.cleaned_data.get('t_number')
        if not val or val.strip() == '':
            return None
        return val.strip()

    def clean_employee_id(self):
        val = self.cleaned_data.get('employee_id')
        if not val or val.strip() == '':
            return None

        normalized = val.strip()
        instance = getattr(self, 'instance', None)
        queryset = Employee.objects.filter(employee_id=normalized)
        if instance and instance.pk:
            queryset = queryset.exclude(pk=instance.pk)
        if queryset.exists():
            raise ValidationError('Employee ID already exists. Please use a unique value.')
        return normalized


class TrainingProgramForm(forms.ModelForm):
    class Meta:
        model = TrainingProgram
        fields = ['name', 'category', 'description', 'duration_hours', 'validity_period', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control'}),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'duration_hours': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.5'}),
            'validity_period': forms.NumberInput(attrs={'class': 'form-control'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'})
        }
        labels = {
            'is_active': 'Active Training Program',
            'duration_hours': 'Duration (Hours)',
            'validity_period': 'Validity Period (Days)',
        }


class EmployeeTrainingForm(forms.ModelForm):
    class Meta:
        model = EmployeeTraining
        fields = ['training', 'target', 'actual', 'status', 'due_date', 'completion_date', 'remarks']
        widgets = {
            'training': forms.Select(attrs={'class': 'form-select'}),
            'target': forms.NumberInput(attrs={'class': 'form-control', 'step': 'any'}),
            'actual': forms.NumberInput(attrs={'class': 'form-control', 'step': 'any'}),
            'status': forms.Select(attrs={'class': 'form-select'}),
            'due_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'completion_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'remarks': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
        }


EmployeeTrainingFormSet = inlineformset_factory(
    Employee,
    EmployeeTraining,
    form=EmployeeTrainingForm,
    extra=1,
    can_delete=True,
)


class TrainingAssignmentForm(forms.ModelForm):
    # support selecting multiple trainings at once via a separate field `trainings`
    trainings = forms.ModelMultipleChoiceField(
        queryset=TrainingProgram.objects.filter(is_active=True).order_by('name'),
        widget=forms.SelectMultiple(attrs={'class': 'form-select', 'multiple': 'multiple'}),
        required=True,
        label='Trainings'
    )

    class Meta:
        model = TrainingAssignment
        # exclude the single `training` FK since we create one TrainingAssignment per selected training
        exclude = ['training', 'created_by', 'created_at', 'updated_at']
        widgets = {
            'assignment_type': forms.Select(attrs={'class': 'form-select'}),
            'assigned_employee': forms.Select(attrs={'class': 'form-select'}),
            'assigned_subshop': forms.Select(attrs={'class': 'form-select'}),
            'assigned_department': forms.Select(attrs={'class': 'form-select'}),
            'assigned_shop': forms.Select(attrs={'class': 'form-select'}),
            'assigned_cost_center': forms.Select(attrs={'class': 'form-select'}),
            'assigned_psa': forms.Select(attrs={'class': 'form-select'}),
            'assigned_fic': forms.Select(attrs={'class': 'form-select'}),
            'assigned_grade_band': forms.TextInput(attrs={'class': 'form-control'}),
            'assigned_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'due_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'completion_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'status': forms.Select(attrs={'class': 'form-select'}),
            'remarks': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'batch': forms.Select(attrs={'class': 'form-select'}),
        }

    def clean(self):
        cleaned_data = super().clean()
        assign_type = cleaned_data.get('assignment_type')
        mapping = {
            'Employee': 'assigned_employee',
            'SubShop': 'assigned_subshop',
            'Shop': 'assigned_shop',
            'Department': 'assigned_department',
            'Cost Center': 'assigned_cost_center',
            'Grade Band': 'assigned_grade_band',
            'PSA': 'assigned_psa',
            'FIC': 'assigned_fic',
        }
        target_field = mapping.get(assign_type)
        if target_field and not cleaned_data.get(target_field):
            raise ValidationError({
                target_field: f'Select a value for {assign_type} when assignment type is {assign_type}.'
            })
        return cleaned_data


class AttendanceForm(forms.ModelForm):
    class Meta:
        model = Attendance
        fields = ['employee', 'training', 'training_date', 'attendance_status', 'duration_hours', 'trainer_name', 'location', 'remarks']
        widgets = {
            'employee': forms.Select(attrs={'class': 'form-select'}),
            'training': forms.Select(attrs={'class': 'form-select'}),
            'training_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'attendance_status': forms.Select(attrs={'class': 'form-select'}),
            'duration_hours': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.5'}),
            'trainer_name': forms.TextInput(attrs={'class': 'form-control'}),
            'location': forms.TextInput(attrs={'class': 'form-control'}),
            'remarks': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
        }


class ReportForm(forms.ModelForm):
    class Meta:
        model = Report
        fields = [
            'report_type', 'export_format', 'title', 'description',
            'employee', 'subshop', 'shop', 'training', 'start_date', 'end_date', 'remarks'
        ]
        widgets = {
            'report_type': forms.Select(attrs={'class': 'form-select'}),
            'export_format': forms.Select(attrs={'class': 'form-select'}),
            'title': forms.TextInput(attrs={'class': 'form-control'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'employee': forms.Select(attrs={'class': 'form-select'}),
            'subshop': forms.Select(attrs={'class': 'form-select'}),
            'shop': forms.Select(attrs={'class': 'form-select'}),
            'training': forms.Select(attrs={'class': 'form-select'}),
            'start_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'end_date': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'remarks': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
        }
