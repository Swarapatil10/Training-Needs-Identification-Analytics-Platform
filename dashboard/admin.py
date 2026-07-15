from django.contrib import admin

from .models import (
    Department,
    Shop,
    SubShop,
    CostCenter,
    PSA,
    FIC,
    Employee,
    TrainingProgram,
    UploadBatch,
    UploadedFile,
    EmployeeTraining,
    TrainingAssignment,
    Attendance,
    Report,
    Notification,
)


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    search_fields = ['name']


@admin.register(Shop)
class ShopAdmin(admin.ModelAdmin):
    list_display = ['name', 'created_at', 'updated_at']
    search_fields = ['name', 'description']


@admin.register(SubShop)
class SubShopAdmin(admin.ModelAdmin):
    list_display = ['shop', 'name', 'created_at', 'updated_at']
    search_fields = ['name', 'description', 'shop__name']
    list_filter = ['shop', 'created_at']


@admin.register(CostCenter)
class CostCenterAdmin(admin.ModelAdmin):
    search_fields = ['code', 'description']


@admin.register(PSA)
class PSAAdmin(admin.ModelAdmin):
    search_fields = ['name']


@admin.register(FIC)
class FICAdmin(admin.ModelAdmin):
    search_fields = ['name']


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ['name', 'employee_id', 't_number', 'shop', 'subshop', 'department', 'cost_center', 'grade_band']
    search_fields = ['name', 'employee_id', 't_number', 'tally_number', 'mobile_number']
    list_filter = ['department', 'shop', 'subshop', 'employment_status', 'grade_band', 'created_at']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(TrainingProgram)
class TrainingProgramAdmin(admin.ModelAdmin):
    list_display = ['name', 'category', 'duration_hours', 'validity_period', 'is_active', 'created_at']
    search_fields = ['name', 'description']
    list_filter = ['category', 'is_active', 'created_at']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(UploadBatch)
class UploadBatchAdmin(admin.ModelAdmin):
    list_display = ['title', 'created_by', 'created_at', 'status', 'total_records']
    search_fields = ['title', 'remarks']
    list_filter = ['status', 'created_at']


@admin.register(UploadedFile)
class UploadedFileAdmin(admin.ModelAdmin):
    list_display = ['original_name', 'batch', 'uploaded_by', 'uploaded_at', 'processed', 'record_count']
    search_fields = ['original_name']
    list_filter = ['processed', 'uploaded_at']


@admin.register(EmployeeTraining)
class EmployeeTrainingAdmin(admin.ModelAdmin):
    list_display = ['employee', 'training', 'upload_batch', 'status', 'completion_percentage']
    search_fields = ['employee__name', 'training__name']
    list_filter = ['status', 'training']


@admin.register(TrainingAssignment)
class TrainingAssignmentAdmin(admin.ModelAdmin):
    list_display = ['training', 'assignment_type', 'assigned_employee', 'assigned_shop', 'status', 'created_at']
    search_fields = ['training__name']
    list_filter = ['assignment_type', 'status', 'created_at']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = ['employee', 'training', 'training_date', 'attendance_status', 'duration_hours', 'trainer_name']
    search_fields = ['employee__name', 'training__name', 'trainer_name']
    list_filter = ['attendance_status', 'training_date', 'training', 'created_at']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    list_display = ['report_type', 'export_format', 'generated_by', 'generated_at', 'title']
    search_fields = ['title', 'report_type']
    list_filter = ['report_type', 'export_format', 'generated_at']
    readonly_fields = ['generated_at']


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ['title', 'notification_type', 'priority', 'sender', 'user', 'recipient_role', 'psa', 'is_read', 'created_at', 'expires_at']
    search_fields = ['title', 'message', 'sender__username', 'user__username', 'recipient_role']
    list_filter = ['notification_type', 'priority', 'is_read', 'created_at', 'expires_at']
    readonly_fields = ['created_at']

