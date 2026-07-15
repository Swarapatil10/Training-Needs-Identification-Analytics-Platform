import re

from django import forms
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from dashboard.models import Shop, PSA, Employee
from .models import UserProfile, EmailTemplate


def validate_password_strength(value):
    if len(value) < 8:
        raise ValidationError('Password must be at least 8 characters long.')
    if not re.search(r'[A-Z]', value):
        raise ValidationError('Password must contain at least one uppercase letter.')
    if not re.search(r'[a-z]', value):
        raise ValidationError('Password must contain at least one lowercase letter.')
    if not re.search(r'\d', value):
        raise ValidationError('Password must contain at least one number.')


class RegisterForm(forms.ModelForm):
    """Register form for User Portal - Creates ONLY User accounts"""
    password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}), label='Password')
    confirm_password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}), label='Confirm Password')
    email = forms.EmailField(widget=forms.EmailInput(attrs={'class': 'form-control'}), label='Email Address')
    phone = forms.CharField(required=False, widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Optional'}), label='Phone Number')

    def clean_password(self):
        password = self.cleaned_data.get('password')
        if password:
            validate_password_strength(password)
        return password

    def clean_email(self):
        email = self.cleaned_data.get('email')
        if email and User.objects.filter(email__iexact=email).exists():
            raise ValidationError('An account with this email already exists.')
        return email

    def clean_username(self):
        username = self.cleaned_data.get('username')
        if username and User.objects.filter(username__iexact=username).exists():
            raise ValidationError('This username is already taken.')
        return username

    class Meta:
        model = User
        fields = ['username', 'email']
        widgets = {
            'username': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Unique username'}),
            'email': forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'your.email@company.com'}),
        }

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get('password')
        confirm_password = cleaned_data.get('confirm_password')
        if password and confirm_password and password != confirm_password:
            raise ValidationError('Passwords do not match.')
        return cleaned_data

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data.get('email')
        return user


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email']
        widgets = {
            'first_name': forms.TextInput(attrs={'class': 'form-control'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
        }


class UserCreateForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}), label='Password')
    confirm_password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}), label='Confirm Password')
    role = forms.ChoiceField(
        choices=[
            ('Admin', 'Admin'),
            ('User', 'User'),
        ],
        widget=forms.Select(attrs={'class': 'form-control'})
    )
    phone = forms.CharField(required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    location = forms.CharField(required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    employee_id = forms.CharField(required=False, widget=forms.TextInput(attrs={'class': 'form-control'}), label='Employee ID')
    assigned_psa = forms.ModelChoiceField(
        queryset=PSA.objects.none(),
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
        label='Assigned PSA'
    )
    assigned_grade = forms.CharField(required=False, widget=forms.TextInput(attrs={'class': 'form-control'}), label='Assigned Grade')
    is_active = forms.BooleanField(
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        label='Is Active (Status)'
    )
    is_locked = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        label='Is Locked'
    )

    def clean_password(self):
        password = self.cleaned_data.get('password')
        if password:
            validate_password_strength(password)
        return password

    class Meta:
        model = User
        fields = ['username', 'email', 'first_name', 'last_name']
        widgets = {
            'username': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'first_name': forms.TextInput(attrs={'class': 'form-control'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control'}),
        }

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get('password')
        confirm_password = cleaned_data.get('confirm_password')
        if password and confirm_password and password != confirm_password:
            raise ValidationError('Passwords do not match.')
        return cleaned_data

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['assigned_psa'].queryset = PSA.objects.all().order_by('name')
        if self.instance and hasattr(self.instance, 'profile'):
            profile = self.instance.profile
            self.fields['assigned_psa'].initial = profile.assigned_psa
            self.fields['assigned_grade'].initial = profile.assigned_grade
            self.fields['employee_id'].initial = profile.employee_id
            self.fields['phone'].initial = profile.phone
            self.fields['location'].initial = profile.location
            self.fields['is_locked'].initial = profile.is_locked

    def save(self, commit=True):
        user = super().save(commit=commit)
        if commit:
            profile, _ = UserProfile.objects.get_or_create(user=user)
            profile.role = self.cleaned_data.get('role') or profile.role
            profile.phone = self.cleaned_data.get('phone', profile.phone)
            profile.location = self.cleaned_data.get('location', profile.location)
            profile.employee_id = self.cleaned_data.get('employee_id', profile.employee_id)
            profile.assigned_psa = self.cleaned_data.get('assigned_psa')
            profile.assigned_grade = self.cleaned_data.get('assigned_grade', profile.assigned_grade)
            profile.is_locked = self.cleaned_data.get('is_locked', profile.is_locked)
            profile.save()
        return user


class UserEditForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}), label='Password')
    confirm_password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}), label='Confirm Password')
    role = forms.ChoiceField(
        choices=[
            ('Admin', 'Admin'),
            ('User', 'User'),
        ],
        widget=forms.Select(attrs={'class': 'form-control'})
    )
    phone = forms.CharField(required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    location = forms.CharField(required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    employee_id = forms.CharField(required=False, widget=forms.TextInput(attrs={'class': 'form-control'}), label='Employee ID')
    assigned_psa = forms.ModelChoiceField(
        queryset=PSA.objects.none(),
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
        label='Assigned PSA'
    )
    assigned_grade = forms.CharField(required=False, widget=forms.TextInput(attrs={'class': 'form-control'}), label='Assigned Grade')
    assigned_shops = forms.ModelMultipleChoiceField(
        queryset=Shop.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs={'class': 'form-select', 'multiple': 'multiple'}),
        label='Assigned Shops (For Shop Heads)'
    )
    is_active = forms.BooleanField(
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        label='Is Active (Status)'
    )
    is_locked = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        label='Is Locked'
    )

    def clean_password(self):
        password = self.cleaned_data.get('password')
        if password:
            validate_password_strength(password)
        return password

    class Meta:
        model = User
        fields = ['username', 'email', 'first_name', 'last_name']
        widgets = {
            'username': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'first_name': forms.TextInput(attrs={'class': 'form-control'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control'}),
        }

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get('password')
        confirm_password = cleaned_data.get('confirm_password')
        if password and confirm_password and password != confirm_password:
            raise ValidationError('Passwords do not match.')
        return cleaned_data

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['assigned_shops'].queryset = Shop.objects.all().order_by('name')
        self.fields['assigned_psa'].queryset = PSA.objects.all().order_by('name')
        if self.instance and hasattr(self.instance, 'profile'):
            profile = self.instance.profile
            self.fields['assigned_shops'].initial = profile.assigned_shops.all()
            self.fields['assigned_psa'].initial = profile.assigned_psa
            self.fields['assigned_grade'].initial = profile.assigned_grade
            self.fields['employee_id'].initial = profile.employee_id
            self.fields['phone'].initial = profile.phone
            self.fields['location'].initial = profile.location
            self.fields['is_locked'].initial = profile.is_locked

    def save(self, commit=True):
        user = super().save(commit=commit)
        if commit:
            profile, _ = UserProfile.objects.get_or_create(user=user)
            profile.role = self.cleaned_data.get('role') or profile.role
            profile.phone = self.cleaned_data.get('phone', profile.phone)
            profile.location = self.cleaned_data.get('location', profile.location)
            profile.employee_id = self.cleaned_data.get('employee_id', profile.employee_id)
            profile.assigned_psa = self.cleaned_data.get('assigned_psa')
            profile.assigned_grade = self.cleaned_data.get('assigned_grade', profile.assigned_grade)
            profile.is_locked = self.cleaned_data.get('is_locked', profile.is_locked)
            profile.save()
            if 'assigned_shops' in self.cleaned_data:
                profile.assigned_shops.set(self.cleaned_data['assigned_shops'])
        return user


class UserResetPasswordForm(forms.Form):
    password = forms.CharField(
        required=False,
        widget=forms.PasswordInput(attrs={'class': 'form-control'}),
        label='Temporary Password'
    )
    confirm_password = forms.CharField(
        required=False,
        widget=forms.PasswordInput(attrs={'class': 'form-control'}),
        label='Confirm Password'
    )

    def clean_password(self):
        password = self.cleaned_data.get('password')
        if password:
            validate_password_strength(password)
        return password

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get('password') or ''
        confirm_password = cleaned.get('confirm_password') or ''
        if password or confirm_password:
            if password != confirm_password:
                raise ValidationError('Passwords do not match.')
        return cleaned


class EnterprisePasswordChangeForm(forms.Form):
    current_password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}), label='Current Password')
    new_password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}), label='New Password')
    confirm_password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}), label='Confirm Password')

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_current_password(self):
        current_password = self.cleaned_data.get('current_password')
        if not self.user.check_password(current_password):
            raise ValidationError('The current password is incorrect.')
        return current_password

    def clean_new_password(self):
        password = self.cleaned_data.get('new_password')
        if password:
            validate_password_strength(password)
        return password

    def clean(self):
        cleaned = super().clean()
        new_password = cleaned.get('new_password')
        confirm_password = cleaned.get('confirm_password')
        if new_password and confirm_password and new_password != confirm_password:
            raise ValidationError('New passwords do not match.')
        return cleaned


class EnterprisePasswordResetConfirmForm(forms.Form):
    new_password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}), label='New Password')
    confirm_password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control'}), label='Confirm Password')

    def clean_new_password(self):
        password = self.cleaned_data.get('new_password')
        if password:
            validate_password_strength(password)
        return password

    def clean(self):
        cleaned = super().clean()
        new_password = cleaned.get('new_password')
        confirm_password = cleaned.get('confirm_password')
        if new_password and confirm_password and new_password != confirm_password:
            raise ValidationError('Passwords do not match.')
        return cleaned


class EmailTemplateForm(forms.ModelForm):
    class Meta:
        model = EmailTemplate
        fields = ['subject', 'body']
        widgets = {
            'subject': forms.TextInput(attrs={'class': 'form-control'}),
            'body': forms.Textarea(attrs={'class': 'form-control', 'rows': 10}),
        }


class UserProfileEditForm(forms.Form):
    email = forms.EmailField(
        required=True,
        widget=forms.EmailInput(attrs={'class': 'form-control'})
    )
    phone = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control'})
    )

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields['email'].initial = user.email
        if hasattr(user, 'profile'):
            self.fields['phone'].initial = user.profile.phone

    def save(self):
        self.user.email = self.cleaned_data['email']
        self.user.save(update_fields=['email'])

        profile = getattr(self.user, 'profile', None)
        if profile:
            profile.phone = self.cleaned_data['phone']
            profile.save(update_fields=['phone'])

        employee = getattr(self.user, 'employee_profile', None)
        if employee:
            employee.email = self.cleaned_data['email']
            employee.mobile_number = self.cleaned_data['phone']
            employee.save(update_fields=['email', 'mobile_number'])
