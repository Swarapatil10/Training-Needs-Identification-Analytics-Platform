from django.urls import path
from . import views
from . import shophead_views

urlpatterns = [
    # User Dashboard
    path('user/dashboard/', views.user_dashboard, name='user_dashboard'),
    path('user/employees/', views.user_employee_list, name='user_employee_list'),
    path('user/reports/', views.user_report_list, name='user_report_list'),
    path('user/tni-upload/', views.user_tni_upload, name='user_tni_upload'),
    path('user/attendance-upload/', views.user_attendance_upload, name='user_attendance_upload'),
    path('user/attendance/', views.user_attendance_list, name='user_attendance_list'),
    
    # Admin Dashboard
    path('upload/<int:batch_id>/<str:action>/', views.upload_approve_reject, name='upload_approve_reject'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('home/', views.dashboard, name='home'),

    # Shop Head Portal
    path('shophead/dashboard/', shophead_views.shophead_dashboard, name='shophead_dashboard'),
    path('shophead/employees/', shophead_views.shophead_employee_list, name='shophead_employee_list'),
    path('shophead/employees/<int:pk>/', shophead_views.shophead_employee_detail, name='shophead_employee_detail'),
    path('shophead/employees/create/', shophead_views.shophead_employee_create, name='shophead_employee_create'),
    path('shophead/employees/<int:pk>/edit/', shophead_views.shophead_employee_edit, name='shophead_employee_edit'),
    path('shophead/employees/<int:pk>/delete/', shophead_views.shophead_employee_delete, name='shophead_employee_delete'),
    path('shophead/employees/export/', shophead_views.shophead_employee_export, name='shophead_employee_export'),
    path('shophead/attendance/', shophead_views.shophead_attendance_list, name='shophead_attendance_list'),
    path('shophead/tni/upload/', shophead_views.shophead_tni_upload, name='shophead_tni_upload'),
    path('shophead/attendance/upload/', shophead_views.shophead_attendance_upload, name='shophead_attendance_upload'),
    path('shophead/attendance/<int:pk>/edit/', shophead_views.shophead_attendance_edit, name='shophead_attendance_edit'),
    path('shophead/attendance/<int:pk>/delete/', shophead_views.shophead_attendance_delete, name='shophead_attendance_delete'),
    path('shophead/attendance/delete-batch/<int:batch_id>/', shophead_views.shophead_attendance_delete_batch, name='shophead_attendance_delete_batch'),
    path('shophead/reports/', shophead_views.shophead_report_list, name='shophead_report_list'),
    path('shophead/reports/generate/', shophead_views.shophead_report_generate, name='shophead_report_generate'),
    path('shophead/activity-log/', shophead_views.shophead_activity_log, name='shophead_activity_log'),
    path('shophead/notifications/', shophead_views.shophead_notification_list, name='shophead_notification_list'),
    path('shophead/notifications/<int:pk>/read/', shophead_views.shophead_read_notification, name='shophead_read_notification'),
    path('shophead/notifications/read-all/', shophead_views.shophead_mark_all_notifications_read, name='shophead_mark_all_notifications_read'),

    # Shop Management
    path('shops/', views.shop_list, name='shop_list'),
    path('shops/<int:pk>/', views.shop_detail, name='shop_detail'),
    path('shops/create/', views.shop_create, name='shop_create'),
    path('shops/<int:pk>/edit/', views.shop_edit, name='shop_edit'),
    path('shops/<int:pk>/delete/', views.shop_delete, name='shop_delete'),
    path('shops/<int:pk>/activate/', views.shop_activate, name='shop_activate'),
    path('shops/<int:pk>/deactivate/', views.shop_deactivate, name='shop_deactivate'),
    path('shops/user-assignment/', views.shop_user_assignment, name='shop_user_assignment'),

    # SubShop Management
    path('subshops/', views.subshop_list, name='subshop_list'),
    path('subshops/<int:pk>/', views.subshop_detail, name='subshop_detail'),
    path('subshops/create/', views.subshop_create, name='subshop_create'),
    path('subshops/<int:pk>/edit/', views.subshop_edit, name='subshop_edit'),
    path('subshops/<int:pk>/delete/', views.subshop_delete, name='subshop_delete'),
    
    # Employee Management
    path('employees/', views.employee_list, name='employee_list'),
    path('employees/<int:pk>/', views.employee_detail, name='employee_detail'),
    path('employees/create/', views.employee_create, name='employee_create'),
    path('employees/<int:pk>/edit/', views.employee_edit, name='employee_edit'),
    path('employees/<int:pk>/delete/', views.employee_delete, name='employee_delete'),
    
    # Training Management
    path('trainings/', views.training_list, name='training_list'),
    path('trainings/create/', views.training_create, name='training_create'),
    path('trainings/<int:pk>/edit/', views.training_edit, name='training_edit'),
    path('trainings/<int:pk>/delete/', views.training_delete, name='training_delete'),
    path('trainings/<int:pk>/', views.training_detail, name='training_detail'),
    path('trainings/<int:pk>/toggle-active/', views.training_toggle_active, name='training_toggle_active'),

    path('export/training/<int:pk>/', views.export_training_report, name='export_training_report'),
    path('export/employees/', views.export_employees_report, name='export_employees_report'),
    path('export/analytics/', views.export_analytics_report, name='export_analytics_report'),

    path('upload/history/', views.upload_history, name='upload_history'),
    path('upload/preview/<int:batch_id>/<int:uploaded_file_id>/', views.upload_preview, name='upload_preview'),
    path('upload/download/<int:batch_id>/<int:uploaded_file_id>/', views.download_updated_excel, name='download_updated_excel'),
    path('upload/file/', views.upload_file, name='upload_file'),
    path('upload/delete/<int:batch_id>/', views.upload_delete, name='upload_delete'),
    path('upload/commit/<int:batch_id>/<int:uploaded_file_id>/', views.upload_commit, name='upload_commit'),
    path('upload/analytics/<int:batch_id>/', views.view_upload_analytics, name='view_upload_analytics'),
    path('upload/approve/<int:batch_id>/', views.approve_upload, name='approve_upload'),
    path('upload/reject/<int:batch_id>/', views.reject_upload, name='reject_upload'),

    path('reports/delete/<int:pk>/', views.delete_report, name='delete_report'),
    path('reports/view/<int:pk>/', views.report_view, name='report_view'),
    path('reports/download/<int:pk>/', views.report_download, name='report_download'),
    path('analytics/', views.analytics, name='analytics'),

    # Training Assignment
    path('trainings/assign/', views.training_assign, name='training_assign'),
    path('trainings/<int:training_id>/remove/', views.training_remove, name='training_remove'),
    
    # Attendance
    path('attendance/upload/', views.attendance_upload, name='attendance_upload'),
    path('attendance/template/', views.attendance_template_download, name='attendance_template_download'),
    path('attendance/update/<int:attendance_id>/', views.attendance_update, name='attendance_update'),
    path('attendance/delete/<int:attendance_id>/', views.attendance_delete, name='attendance_delete'),
    path('attendance/', views.attendance_list, name='attendance_list'),
    
    # Analytics
    path('analytics/shop/<int:pk>/', views.analytics_shop, name='analytics_shop'),
    path('analytics/subshop/<int:pk>/', views.analytics_subshop, name='analytics_subshop'),
    path('analytics/employee/<int:pk>/', views.analytics_employee, name='analytics_employee'),
    
    # Reports
    path('reports/', views.report_list, name='report_list'),
    path('reports/generate/', views.report_generate, name='report_generate'),

    # Notifications
    path('notifications/', views.notification_list, name='notification_list'),
    path('notifications/<int:pk>/read/', views.read_notification, name='read_notification'),
    path('notifications/<int:pk>/delete/', views.delete_notification, name='delete_notification'),
    path('notifications/read-all/', views.mark_all_notifications_read, name='mark_all_notifications_read'),

    # Activity & Security
    path('activity-log/', views.activity_log, name='activity_log'),
    path('security-log/', views.security_log, name='security_log'),
]