from django.contrib.auth.models import User
from django.db import models
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from django.utils import timezone


class Department(models.Model):
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class Shop(models.Model):
    STATUS_CHOICES = [
        ('Active', 'Active'),
        ('Inactive', 'Inactive'),
        ('Pending', 'Pending'),
    ]

    name = models.CharField(max_length=120, unique=True)
    shop_code = models.CharField(max_length=60, unique=True, blank=True, null=True)
    psa = models.ForeignKey('dashboard.PSA', null=True, blank=True, on_delete=models.SET_NULL, related_name='shops')
    description = models.TextField(blank=True)
    status = models.CharField(max_length=40, choices=STATUS_CHOICES, default='Active')
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_shops')
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='updated_shops')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        indexes = [
            models.Index(fields=['status']),
            models.Index(fields=['is_active']),
            models.Index(fields=['shop_code']),
        ]
    @property
    def total_trainings(self):
        return EmployeeTraining.objects.filter(employee__shop=self).count()

    @property
    def completed_trainings(self):
        return EmployeeTraining.objects.filter(
            employee__shop=self,
            status='Completed'
        ).count()

    @property
    def compliance_percentage(self):
        total = self.total_trainings
        if total == 0:
            return 0
        return round((self.completed_trainings / total) * 100, 2)

    @property
    def assigned_users(self):
        return User.objects.filter(profile__assigned_shops=self).order_by('username').distinct()

    @property
    def assigned_user_display(self):
        assigned_user = self.assigned_users.first()
        if assigned_user is None:
            return 'Unassigned'
        return assigned_user.get_full_name() or assigned_user.username


class SubShop(models.Model):
    shop = models.ForeignKey(Shop, related_name='subshops', on_delete=models.CASCADE)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['shop', 'name']
        unique_together = ('shop', 'name')

    def __str__(self):
        return f"{self.shop.name} - {self.name}"

    @property
    def employee_count(self):
        return self.employees.count()

    @property
    def total_trainings(self):
        return EmployeeTraining.objects.filter(employee__subshop=self).count()

    @property
    def completed_trainings(self):
        return EmployeeTraining.objects.filter(
            employee__subshop=self,
            status='Completed'
        ).count()

    @property
    def compliance_percentage(self):
        total = self.total_trainings
        if total == 0:
            return 0
        return round((self.completed_trainings / total) * 100, 2)


class CostCenter(models.Model):
    code = models.CharField(max_length=80, unique=True)
    description = models.CharField(max_length=180, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['code']

    def __str__(self):
        return self.code


class PSA(models.Model):
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class FIC(models.Model):
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class Employee(models.Model):
    employee_id = models.CharField(max_length=80, blank=True, null=True, unique=True)
    t_number = models.CharField(max_length=80, blank=True, null=True, unique=True)
    tally_number = models.CharField(max_length=80, blank=True, null=True)
    name = models.CharField(max_length=220)
    mobile_number = models.CharField(max_length=20, blank=True)
    email = models.EmailField(max_length=254, blank=True, null=True)
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.SET_NULL)
    shop = models.ForeignKey(Shop, null=True, blank=True, related_name='employees', on_delete=models.SET_NULL)
    subshop = models.ForeignKey(SubShop, null=True, blank=True, related_name='employees', on_delete=models.SET_NULL)
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.SET_NULL)
    grade_band = models.CharField(max_length=80, blank=True)
    psa = models.ForeignKey(PSA, null=True, blank=True, on_delete=models.SET_NULL)
    fic = models.ForeignKey(FIC, null=True, blank=True, on_delete=models.SET_NULL)
    designation = models.CharField(max_length=180, blank=True)
    employment_status = models.CharField(max_length=80, blank=True)
    date_joined = models.DateField(null=True, blank=True)
    profile_user = models.OneToOneField(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='employee_profile')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        indexes = [
            models.Index(fields=['t_number']),
            models.Index(fields=['employee_id']),
            models.Index(fields=['shop']),
            models.Index(fields=['subshop']),
        ]

    def __str__(self):
        return f"{self.name} ({self.t_number})"

    @property
    def assigned_trainings_count(self):
        return self.training_records.filter(status__in=['Assigned', 'Pending']).count()

    @property
    def completed_trainings_count(self):
        return self.training_records.filter(status='Completed').count()

    @property
    def pending_trainings_count(self):
        return self.training_records.filter(status__in=['Pending', 'Overdue']).count()

    @property
    def compliance_percentage(self):
        total = self.training_records.count()
        if total == 0:
            return 0
        completed = self.training_records.filter(status='Completed').count()
        return round((completed / total) * 100, 2)

    @property
    def training_status(self):
        total = self.training_records.count()
        if total == 0:
            return "Not Assigned"
        pending = self.training_records.filter(status__in=['Pending', 'Overdue']).count()
        if pending == 0:
            return "Completed"
        return "Pending"

    @property
    def attendance_status(self):
        records = self.attendance_records.all()
        if not records.exists():
            return "No Records"
        if records.filter(attendance_status='Pending').exists():
            return "Pending"
        return "Completed"


class TrainingProgram(models.Model):
    CATEGORY_CHOICES = [
        ('Safety', 'Safety'),
        ('Technical', 'Technical'),
        ('Quality', 'Quality'),
        ('Behavioural', 'Behavioural'),
        ('Compliance', 'Compliance'),
    ]

    name = models.CharField(max_length=220, unique=True)
    category = models.CharField(max_length=50, choices=CATEGORY_CHOICES, default='Technical')
    description = models.TextField(blank=True)
    duration_hours = models.FloatField(default=0)
    validity_period = models.IntegerField(default=365, help_text="Validity period in days")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        indexes = [
            models.Index(fields=['category']),
            models.Index(fields=['is_active']),
        ]

    def __str__(self):
        return f"{self.name} ({self.category})"


class UploadBatch(models.Model):
    STATUS_PENDING = 'Pending'
    STATUS_PROCESSING = 'Processing'
    STATUS_COMPLETED = 'Completed'
    STATUS_FAILED = 'Failed'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_PROCESSING, 'Processing'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_FAILED, 'Failed'),
    ]

    title = models.CharField(max_length=220)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    upload_year = models.IntegerField(default=timezone.now().year)
    upload_type = models.CharField(max_length=50, choices=[('TNI', 'TNI'), ('Attendance', 'Attendance')], default='TNI')
    status = models.CharField(max_length=40, choices=STATUS_CHOICES, default=STATUS_PENDING)
    approval_status = models.CharField(max_length=40, choices=[('Pending', 'Pending'), ('Approved', 'Approved'), ('Rejected', 'Rejected')], default='Pending')
    rejection_reason = models.TextField(blank=True, null=True)
    total_records = models.PositiveIntegerField(default=0)
    processed_at = models.DateTimeField(null=True, blank=True)
    remarks = models.TextField(blank=True)

    def __str__(self):
        return f"{self.title} ({self.created_at:%Y-%m-%d})"

    def get_financial_year(self):
        """Return upload year formatted as financial year (e.g., 2026 -> 2025-26)"""
        prev_year = self.upload_year - 1
        curr_year_suffix = str(self.upload_year)[-2:]
        return f"{prev_year}-{curr_year_suffix}"


@receiver(pre_delete, sender=UploadBatch)
def delete_upload_batch_related_records(sender, instance, **kwargs):
    instance.training_records.all().delete()
    instance.attendance_records.all().delete()
    instance.audit_trails.all().delete()


class UploadedFile(models.Model):
    batch = models.ForeignKey(UploadBatch, related_name='uploaded_files', on_delete=models.CASCADE)
    original_name = models.CharField(max_length=220)
    file = models.FileField(upload_to='uploads/%Y/%m/')
    uploaded_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    processed = models.BooleanField(default=False)
    record_count = models.PositiveIntegerField(default=0)
    remarks = models.TextField(blank=True)

    def __str__(self):
        return self.original_name


class UploadAuditTrail(models.Model):
    batch = models.ForeignKey(UploadBatch, related_name='audit_trails', null=True, blank=True, on_delete=models.SET_NULL)
    uploaded_file = models.ForeignKey(UploadedFile, related_name='audit_trails', null=True, blank=True, on_delete=models.SET_NULL)
    employee = models.ForeignKey(Employee, related_name='audit_trails', null=True, blank=True, on_delete=models.SET_NULL)
    employee_name = models.CharField(max_length=220, blank=True)
    employee_reference = models.CharField(max_length=120, blank=True)
    sheet_name = models.CharField(max_length=220, blank=True)
    cell_reference = models.CharField(max_length=20, blank=True)
    field_name = models.CharField(max_length=220, blank=True)
    old_value = models.TextField(blank=True)
    new_value = models.TextField(blank=True)
    updated_by = models.CharField(max_length=220, blank=True)
    updated_on = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-updated_on']

    def __str__(self):
        return f"{self.field_name} -> {self.new_value}"


class EmployeeTraining(models.Model):
    STATUS_CHOICES = [
        ('Completed', 'Completed'),
        ('Pending', 'Pending'),
        ('Overdue', 'Overdue'),
        ('Not Started', 'Not Started'),
        ('Flagged', 'Flagged'),
    ]

    employee = models.ForeignKey(Employee, related_name='training_records', on_delete=models.CASCADE)
    training = models.ForeignKey(TrainingProgram, related_name='employee_trainings', on_delete=models.CASCADE)
    upload_batch = models.ForeignKey(UploadBatch, related_name='training_records', null=True, blank=True, on_delete=models.SET_NULL)
    is_manual = models.BooleanField(default=False)
    is_assigned = models.BooleanField(default=False)
    target = models.FloatField(null=True, blank=True)
    actual = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=40, choices=STATUS_CHOICES, default='Pending')
    completion_percentage = models.FloatField(default=0)
    due_date = models.DateField(null=True, blank=True)
    completion_date = models.DateField(null=True, blank=True)
    remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('employee', 'training')

    def __str__(self):
        return f"{self.employee} - {self.training}"


class TrainingAssignment(models.Model):
    ASSIGNMENT_TYPE_CHOICES = [
        ('Employee', 'Employee'),
        ('SubShop', 'SubShop'),
        ('Shop', 'Shop'),
        ('Department', 'Department'),
        ('Cost Center', 'Cost Center'),
        ('Grade Band', 'Grade Band'),
        ('PSA', 'PSA'),
        ('FIC', 'FIC'),
    ]

    STATUS_CHOICES = [
        ('Assigned', 'Assigned'),
        ('Pending', 'Pending'),
        ('Completed', 'Completed'),
        ('Expired', 'Expired'),
    ]

    training = models.ForeignKey(TrainingProgram, related_name='assignments', on_delete=models.CASCADE)
    batch = models.ForeignKey(UploadBatch, null=True, blank=True, on_delete=models.SET_NULL)
    assignment_type = models.CharField(max_length=40, choices=ASSIGNMENT_TYPE_CHOICES)
    assigned_employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.SET_NULL)
    assigned_subshop = models.ForeignKey(SubShop, null=True, blank=True, on_delete=models.SET_NULL)
    assigned_department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.SET_NULL)
    assigned_shop = models.ForeignKey(Shop, null=True, blank=True, on_delete=models.SET_NULL)
    assigned_cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.SET_NULL)
    assigned_grade_band = models.CharField(max_length=80, blank=True)
    assigned_psa = models.ForeignKey(PSA, null=True, blank=True, on_delete=models.SET_NULL)
    assigned_fic = models.ForeignKey(FIC, null=True, blank=True, on_delete=models.SET_NULL)
    assigned_date = models.DateField(default=timezone.now)
    due_date = models.DateField(null=True, blank=True)
    completion_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=40, choices=STATUS_CHOICES, default='Assigned')
    completion_percentage = models.FloatField(default=0)
    remarks = models.TextField(blank=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['assignment_type']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"{self.assignment_type} - {self.training}"


class Attendance(models.Model):
    ATTENDANCE_STATUS_CHOICES = [
        ('Completed', 'Completed'),
        ('Pending', 'Pending'),
    ]

    ATTENDANCE_STATUS_MAP = {
        'present': 'Completed',
        'absent': 'Pending',
        'completed': 'Completed',
        'pending': 'Pending',
    }

    employee = models.ForeignKey(Employee, related_name='attendance_records', on_delete=models.CASCADE)
    training = models.ForeignKey(TrainingProgram, related_name='attendance_records', on_delete=models.CASCADE)
    upload_batch = models.ForeignKey(UploadBatch, related_name='attendance_records', null=True, blank=True, on_delete=models.SET_NULL)
    training_date = models.DateField()
    attendance_status = models.CharField(max_length=20, choices=ATTENDANCE_STATUS_CHOICES)
    approval_status = models.CharField(max_length=40, choices=[('Pending', 'Pending'), ('Approved', 'Approved'), ('Rejected', 'Rejected')], default='Pending')
    rejection_reason = models.TextField(blank=True, null=True)
    duration_hours = models.FloatField(default=0)
    trainer_name = models.CharField(max_length=220, blank=True)
    location = models.CharField(max_length=220, blank=True)
    remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-training_date']
        unique_together = ('employee', 'training', 'training_date')
        indexes = [
            models.Index(fields=['employee']),
            models.Index(fields=['training']),
            models.Index(fields=['training_date']),
        ]

    def __str__(self):
        return f"{self.employee} - {self.training} ({self.training_date})"

    @property
    def normalized_status(self):
        return self.ATTENDANCE_STATUS_MAP.get(str(self.attendance_status or '').strip().lower(), self.attendance_status)

    @property
    def status_badge_class(self):
        return 'success' if self.normalized_status == 'Completed' else 'danger'


class Report(models.Model):
    REPORT_TYPE_CHOICES = [
        ('Summary', 'Summary Report'),
        ('Training', 'Training Report'),
        ('Employee', 'Employee Report'),
        ('Attendance', 'Attendance Report'),
        ('Assignment', 'Assignment Report'),
    ]

    EXPORT_FORMAT_CHOICES = [
        ('PDF', 'PDF'),
        ('Excel', 'Excel'),
    ]

    report_type = models.CharField(max_length=50, choices=REPORT_TYPE_CHOICES)
    export_format = models.CharField(max_length=20, choices=EXPORT_FORMAT_CHOICES, default='PDF')
    title = models.CharField(max_length=220, blank=True)
    description = models.TextField(blank=True)
    generated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    generated_at = models.DateTimeField(auto_now_add=True)
    file_path = models.FileField(upload_to='reports/%Y/%m/', blank=True, null=True)
    record_count = models.PositiveIntegerField(default=0)
    file_size = models.PositiveIntegerField(default=0)
    employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.SET_NULL)
    subshop = models.ForeignKey(SubShop, null=True, blank=True, on_delete=models.SET_NULL)
    shop = models.ForeignKey(Shop, null=True, blank=True, on_delete=models.SET_NULL)
    training = models.ForeignKey(TrainingProgram, null=True, blank=True, on_delete=models.SET_NULL)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    remarks = models.TextField(blank=True)
    applied_filters = models.JSONField(default=dict, blank=True)
    batch_label = models.CharField(max_length=220, blank=True)
    financial_year = models.CharField(max_length=20, blank=True)

    class Meta:
        ordering = ['-generated_at']
        indexes = [
            models.Index(fields=['report_type']),
            models.Index(fields=['generated_at']),
        ]

    def __str__(self):
        return f"{self.report_type} - {self.generated_at:%Y-%m-%d}"


class AnalyticsSnapshot(models.Model):
    """
    Historical analytics snapshot for a specific upload batch.
    Stores KPI cards, chart data, and filter options at the time of upload.
    Used to provide read-only historical analytics views without affecting current dashboard.
    """
    upload_batch = models.OneToOneField(UploadBatch, related_name='analytics_snapshot', on_delete=models.CASCADE)
    
    # KPI Cards Data
    total_employees = models.PositiveIntegerField(default=0)
    total_psas = models.PositiveIntegerField(default=0)
    total_training_programs = models.PositiveIntegerField(default=0)
    total_training_assignments = models.PositiveIntegerField(default=0)
    completed_trainings = models.PositiveIntegerField(default=0)
    pending_trainings = models.PositiveIntegerField(default=0)
    completed_percentage = models.FloatField(default=0)
    pending_percentage = models.FloatField(default=0)
    
    # Chart Data (stored as JSON for flexibility)
    status_pie_labels = models.JSONField(default=list)
    status_pie_values = models.JSONField(default=list)
    department_labels = models.JSONField(default=list)
    department_values = models.JSONField(default=list)
    psa_labels = models.JSONField(default=list)
    psa_values = models.JSONField(default=list)
    
    # Filter Options (available values for dropdown filters)
    psa_options = models.JSONField(default=list)  # List of PSA names
    employee_options = models.JSONField(default=list)  # List of employee IDs and names
    training_options = models.JSONField(default=list)  # List of training IDs and names
    status_options = models.JSONField(default=list)  # ['Completed', 'Pending', 'Overdue', ...]
    
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['upload_batch']),
            models.Index(fields=['created_at']),
        ]
    
    def __str__(self):
        return f"Analytics for {self.upload_batch.title} ({self.created_at:%Y-%m-%d})"


class Notification(models.Model):
    class NotificationType(models.TextChoices):
        INFORMATION = 'Information', 'Information'
        REMINDER = 'Reminder', 'Reminder'
        TRAINING = 'Training', 'Training'
        ANNOUNCEMENT = 'Announcement', 'Announcement'
        WARNING = 'Warning', 'Warning'

    class Priority(models.TextChoices):
        LOW = 'Low', 'Low'
        MEDIUM = 'Medium', 'Medium'
        HIGH = 'High', 'High'

    class RecipientScope(models.TextChoices):
        ALL = 'all', 'All Users'
        SELECTED = 'selected', 'Selected Users'
        PSA = 'psa', 'PSA Filtered'

    title = models.CharField(max_length=220)
    message = models.TextField()
    notification_type = models.CharField(
        max_length=20,
        choices=NotificationType.choices,
        default=NotificationType.INFORMATION,
    )
    recipient_scope = models.CharField(
        max_length=20,
        choices=RecipientScope.choices,
        default=RecipientScope.SELECTED,
    )
    sender = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='sent_notifications',
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='notifications',
        null=True,
        blank=True,
    )
    recipient_role = models.CharField(max_length=80, blank=True)
    psa = models.ForeignKey(
        'dashboard.PSA',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='notifications',
    )
    priority = models.CharField(
        max_length=10,
        choices=Priority.choices,
        default=Priority.MEDIUM,
    )
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    link = models.CharField(max_length=255, blank=True, null=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['is_read']),
            models.Index(fields=['created_at']),
            models.Index(fields=['expires_at']),
            models.Index(fields=['recipient_role']),
        ]

    def __str__(self):
        return f"{self.title} ({self.notification_type})"

    @property
    def recipient(self):
        return self.user

    @property
    def is_expired(self):
        return self.expires_at is not None and self.expires_at <= timezone.now()

    def mark_as_read(self):
        if not self.is_read:
            self.is_read = True
            self.save(update_fields=['is_read'])


class SystemAuditLog(models.Model):
    timestamp = models.DateTimeField(default=timezone.now)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    username_str = models.CharField(max_length=220, blank=True)
    role = models.CharField(max_length=80, blank=True)
    shop = models.ForeignKey(Shop, on_delete=models.SET_NULL, null=True, blank=True)
    shop_str = models.CharField(max_length=220, blank=True)
    module = models.CharField(max_length=120)
    action = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    old_value = models.TextField(blank=True)
    new_value = models.TextField(blank=True)
    changed_field = models.CharField(max_length=120, blank=True, default='')
    record_id = models.CharField(max_length=120, blank=True, default='')
    remarks = models.TextField(blank=True)
    upload_batch = models.ForeignKey(UploadBatch, on_delete=models.SET_NULL, null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ['-timestamp']

    def __str__(self):
        return f"{self.action} on {self.module} ({self.timestamp:%Y-%m-%d %H:%M})"

