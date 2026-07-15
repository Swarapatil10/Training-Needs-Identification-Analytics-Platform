from django.contrib.auth.models import User
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver


class UserProfile(models.Model):
    ROLE_CHOICES = [
        ('Admin', 'Admin'),
        ('User', 'User'),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    role = models.CharField(max_length=30, choices=ROLE_CHOICES, default='User')
    phone = models.CharField(max_length=20, blank=True)
    location = models.CharField(max_length=120, blank=True)
    assigned_shops = models.ManyToManyField('dashboard.Shop', blank=True, related_name='shop_profiles')
    
    # New Fields
    employee_id = models.CharField(max_length=80, blank=True, null=True)
    assigned_psa = models.ForeignKey('dashboard.PSA', blank=True, null=True, on_delete=models.SET_NULL, related_name='profiles')
    assigned_grade = models.CharField(max_length=80, blank=True)
    must_change_password = models.BooleanField(default=False)
    is_locked = models.BooleanField(default=False)
    failed_login_count = models.PositiveIntegerField(default=0)
    last_failed_login = models.DateTimeField(null=True, blank=True)
    password_changed_at = models.DateTimeField(null=True, blank=True)
    last_login_at = models.DateTimeField(null=True, blank=True)
    last_logout_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.user.username} ({self.role})"


class EmailTemplate(models.Model):
    TEMPLATE_TYPES = [
        ('Welcome Email', 'Welcome Email'),
        ('Shop Assignment', 'Shop Assignment'),
        ('Shop Reassignment', 'Shop Reassignment'),
        ('Password Reset', 'Password Reset'),
        ('Password Reset Approved', 'Password Reset Approved'),
        ('Password Reset Rejected', 'Password Reset Rejected'),
        ('Account Activated', 'Account Activated'),
        ('Account Deactivated', 'Account Deactivated'),
        ('User Created', 'User Created'),
        ('Bulk Email', 'Bulk Email'),
    ]

    template_type = models.CharField(max_length=50, choices=TEMPLATE_TYPES, unique=True)
    subject = models.CharField(max_length=255)
    body = models.TextField(help_text="Use placeholders like {name}, {username}, {password}, {shop}, {training}, etc.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.template_type

    @classmethod
    def get_template(cls, template_type):
        defaults = {
            'Welcome Email': {
                'subject': 'Welcome to Tata Motors TNI Portal - Account Details',
                'body': 'Dear {name},\n\nWe are pleased to welcome you to the Tata Motors Training Need Identification (TNI) Portal. Your user account has been successfully created.\n\nPlease find your official account credentials below:\n\nEmployee ID: {employee_id}\nUsername: {username}\nTemporary Password: {password}\nAssigned Role: {role}\n\nYou can access the portal and log in using the link below:\n{login_url}\n\nFor security purposes, you are required to change your temporary password immediately upon your first login.\n\nShould you face any difficulties or have any questions, please contact the portal administrator or HR department.\n\nBest regards,\n\nTNI Administration Team\nTata Motors Limited'
            },
            'Shop Assignment': {
                'subject': 'Shop Assignment - Tata TNI System',
                'body': 'Hello {name},\n\nYou have been assigned to {shop}.\n\nPlease log in using your registered username \"{username}\".\nLogin URL: {login_url}\n\nRegards,\nTata Motors HR'
            },
            'Shop Reassignment': {
                'subject': 'Shop Reassignment - Tata TNI System',
                'body': 'Hello {name},\n\nYour shop assignment has changed from {previous_shop} to {new_shop}.\n\nPlease review the updated access on the portal.\n\nRegards,\nTata Motors HR'
            },
            'Password Reset Approved': {
                'subject': 'Password Reset Approved - Tata TNI System',
                'body': 'Hello {name},\n\nYour password reset request has been approved.\n\nTemporary Password: {password}\n\nPlease change it at the next login.\n\nRegards,\nTata Motors HR'
            },
            'Password Reset Rejected': {
                'subject': 'Password Reset Rejected - Tata TNI System',
                'body': 'Hello {name},\n\nYour password reset request was rejected.\n\nRemarks: {remarks}\n\nPlease contact the administrator for details.\n\nRegards,\nTata Motors HR'
            },
            'Account Activated': {
                'subject': 'Account Activated - Tata TNI System',
                'body': 'Hello {name},\n\nYour account has been activated successfully.\n\nYou can now log in to the Tata TNI System.\n\nRegards,\nTata Motors HR'
            },
            'Account Deactivated': {
                'subject': 'Account Deactivated - Tata TNI System',
                'body': 'Hello {name},\n\nYour account has been deactivated by the administrator.\n\nPlease contact HR if you need assistance.\n\nRegards,\nTata Motors HR'
            },
            'Attendance Reminder': {
                'subject': 'Reminder: Upload Attendance for {shop}',
                'body': 'Hello {name},\n\nThis is a reminder to upload the attendance for your assigned shop ({shop}) for the training program: {training}.\n\nRegards,\nTNI Admin'
            },
            'Training Reminder': {
                'subject': 'TNI Training Reminder',
                'body': 'Hello {name},\n\nThis is to remind you about the scheduled training program: {training} on {date}.\n\nRegards,\nTNI Admin'
            },
            'Attendance Approval': {
                'subject': 'Attendance Upload Approved: {batch_name}',
                'body': 'Hello {name},\n\nYour attendance upload batch "{batch_name}" has been approved by the HR Admin.\n\nRegards,\nTNI Admin'
            },
            'Attendance Rejection': {
                'subject': 'Attendance Upload Rejected: {batch_name}',
                'body': 'Hello {name},\n\nYour attendance upload batch "{batch_name}" has been rejected.\n\nRemarks: {remarks}\n\nPlease recheck and upload again.\n\nRegards,\nTNI Admin'
            },
            'Monthly Summary': {
                'subject': 'TNI Monthly Summary',
                'body': 'Hello {name},\n\nHere is the monthly TNI summary:\n\nTotal Employees: {total_employees}\nCompleted Trainings: {completed_trainings}\nPending Trainings: {pending_trainings}\nCompliance: {compliance_percentage}%\n\nRegards,\nTNI Admin'
            },
            'Password Reset': {
                'subject': 'TNI Password Reset',
                'body': 'Hello {name},\n\nYour password has been reset by the Admin.\n\nNew Temporary Password: {password}\n\nPlease change it after logging in.\n\nRegards,\nTNI Admin'
            },
            'User Created': {
                'subject': 'New Account Created',
                'body': 'Hello Admin,\n\nA new user account has been created.\n\nUsername: {username}\nEmail: {email}\nRole: {role}\n\nRegards,\nTNI Portal'
            },
            'Bulk Email': {
                'subject': '{subject}',
                'body': '{message}'
            }
        }
        val = defaults.get(template_type, {'subject': 'TNI Notification', 'body': 'Hello,\n\n{message}'})
        obj, created = cls.objects.get_or_create(
            template_type=template_type,
            defaults=val
        )
        return obj


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.create(user=instance)
    else:
        if not hasattr(instance, 'profile'):
            UserProfile.objects.create(user=instance)


class SecurityAlertLog(models.Model):
    ACTION_LOGIN_SUCCESS = 'LOGIN_SUCCESS'
    ACTION_LOGIN_FAILED = 'LOGIN_FAILED'
    ACTION_PASSWORD_RESET = 'PASSWORD_RESET'
    ACTION_LOGOUT = 'LOGOUT'
    ACTION_ACCOUNT_LOCKED = 'ACCOUNT_LOCKED'
    ACTION_PASSWORD_CHANGED = 'PASSWORD_CHANGED'
    ACTION_ACCOUNT_UNLOCKED = 'ACCOUNT_UNLOCKED'
    ACTION_LOCKED_LOGIN_ATTEMPT = 'LOCKED_LOGIN_ATTEMPT'

    ACTION_CHOICES = [
        (ACTION_LOGIN_SUCCESS, 'Login Success'),
        (ACTION_LOGIN_FAILED, 'Login Failed'),
        (ACTION_PASSWORD_RESET, 'Password Reset'),
        (ACTION_LOGOUT, 'Logout'),
        (ACTION_ACCOUNT_LOCKED, 'Account Locked'),
        (ACTION_PASSWORD_CHANGED, 'Password Changed'),
        (ACTION_ACCOUNT_UNLOCKED, 'Account Unlocked'),
        (ACTION_LOCKED_LOGIN_ATTEMPT, 'Locked Login Attempt'),
    ]

    username = models.CharField(max_length=150, blank=True)
    action = models.CharField(max_length=80, choices=ACTION_CHOICES, blank=True, default='')
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    browser = models.CharField(max_length=255, blank=True, default='')
    operating_system = models.CharField(max_length=255, blank=True, default='')
    role = models.CharField(max_length=30, blank=True, default='')
    status = models.CharField(max_length=20, blank=True, default='Info')
    timestamp = models.DateTimeField(auto_now_add=True)
    reason = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return f"{self.username} - {self.action} - {self.reason} at {self.timestamp}"


