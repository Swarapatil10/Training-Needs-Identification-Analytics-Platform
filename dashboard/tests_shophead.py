import json
from datetime import date
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.urls import reverse
from dashboard.models import Shop, Employee, TrainingProgram, Attendance, UploadBatch, Report, SystemAuditLog, Notification, EmployeeTraining
from users.models import UserProfile

class ShopHeadPortalTests(TestCase):
    def setUp(self):
        self.client = Client()
        
        # Create Admin
        self.admin = User.objects.create_superuser(username='admin', password='password')
        self.admin.profile.role = 'Admin'
        self.admin.profile.save()
        
        # Create Shop Head
        self.shop_head = User.objects.create_user(username='shophead', password='password')
        self.shop_head.profile.role = 'User'
        self.shop_head.profile.save()
        
        # Create normal employee user
        self.employee_user = User.objects.create_user(username='employee', password='password')
        self.employee_user.profile.role = 'User'
        self.employee_user.profile.save()
        
        # Create Shops
        self.shop_biw = Shop.objects.create(name='BIW')
        self.shop_paint = Shop.objects.create(name='Paint')
        
        # Assign BIW to Shop Head
        self.shop_head.profile.assigned_shops.add(self.shop_biw)
        
        # Create Employees
        self.emp_biw = Employee.objects.create(
            name='John BIW',
            t_number='T1001',
            employee_id='E1001',
            shop=self.shop_biw,
            grade_band='O3'
        )
        self.emp_paint = Employee.objects.create(
            name='Alice Paint',
            t_number='T1002',
            employee_id='E1002',
            shop=self.shop_paint,
            grade_band='O4'
        )
        
        # Create Training
        self.training = TrainingProgram.objects.create(name='Quality Standards', is_active=True)

    def test_shophead_dashboard_access_control(self):
        # 1. Anonymous user redirected to login
        response = self.client.get(reverse('shophead_dashboard'))
        self.assertEqual(response.status_code, 302)
        
        # 2. Normal employee user denied (403)
        self.client.login(username='employee', password='password')
        response = self.client.get(reverse('shophead_dashboard'))
        self.assertEqual(response.status_code, 403)
        
        # 3. Shop Head allowed (200)
        self.client.login(username='shophead', password='password')
        response = self.client.get(reverse('shophead_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'BIW')
        self.assertNotContains(response, 'Paint')

    def test_employee_list_data_isolation(self):
        self.client.login(username='shophead', password='password')
        response = self.client.get(reverse('shophead_employee_list'))
        self.assertEqual(response.status_code, 200)
        
        # Should contain BIW employee, not Paint employee
        self.assertContains(response, 'John BIW')
        self.assertNotContains(response, 'Alice Paint')

    def test_employee_create_and_security(self):
        self.client.login(username='shophead', password='password')
        
        # Try creating employee in BIW (Allowed)
        response = self.client.post(reverse('shophead_employee_create'), {
            't_number': 'T9999',
            'employee_id': 'E9999',
            'name': 'Valid BIW Worker',
            'shop': self.shop_biw.pk,
            'grade_band': 'O3',
            'mobile_number': '9876543210',
            'employment_status': 'Active',
            'training_records-TOTAL_FORMS': '0',
            'training_records-INITIAL_FORMS': '0',
            'training_records-MIN_NUM_FORMS': '0',
            'training_records-MAX_NUM_FORMS': '1000'
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Employee.objects.filter(t_number='T9999').exists())
        
        # Verify IP-aware audit log recorded
        audit = SystemAuditLog.objects.filter(action='EMPLOYEE_CREATE').first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.ip_address, '127.0.0.1')
        self.assertEqual(audit.user, self.shop_head)
        
        # Try creating employee in Paint (Denied via Form field validation since queryset is filtered to allowed_shops)
        response = self.client.post(reverse('shophead_employee_create'), {
            't_number': 'T8888',
            'employee_id': 'E8888',
            'name': 'Invalid Paint Worker',
            'shop': self.shop_paint.pk,
            'grade_band': 'O3',
            'mobile_number': '9876543210',
            'employment_status': 'Active',
            'training_records-TOTAL_FORMS': '0',
            'training_records-INITIAL_FORMS': '0',
            'training_records-MIN_NUM_FORMS': '0',
            'training_records-MAX_NUM_FORMS': '1000'
        })
        self.assertFalse(Employee.objects.filter(t_number='T8888').exists())

    def test_employee_edit_data_isolation(self):
        self.client.login(username='shophead', password='password')
        
        # Try editing BIW employee (Allowed)
        response = self.client.get(reverse('shophead_employee_edit', args=[self.emp_biw.pk]))
        self.assertEqual(response.status_code, 200)
        
        # Try editing Paint employee (Denied - 404)
        response = self.client.get(reverse('shophead_employee_edit', args=[self.emp_paint.pk]))
        self.assertEqual(response.status_code, 404)

    def test_attendance_list_data_isolation(self):
        batch = UploadBatch.objects.create(title="Test Batch", created_by=self.admin)
        Attendance.objects.create(
            employee=self.emp_biw,
            training=self.training,
            training_date=date(2026, 7, 7),
            attendance_status='Completed',
            upload_batch=batch
        )
        Attendance.objects.create(
            employee=self.emp_paint,
            training=self.training,
            training_date=date(2026, 7, 7),
            attendance_status='Completed',
            upload_batch=batch
        )
        
        self.client.login(username='shophead', password='password')
        response = self.client.get(reverse('shophead_attendance_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'John BIW')
        self.assertNotContains(response, 'Alice Paint')

    def test_attendance_upload_validation_isolation(self):
        self.client.login(username='shophead', password='password')
        
        # Create CSV file with cross-shop data (Paint employee)
        import io
        csv_data = "T_No,Employee_Name,PSA,Grade,Training_Name,Training_Date,Attendance_Status,Duration_Hours,Trainer_Name\n" \
                   "T1002,Alice Paint,PSA1,Grade A,Quality Standards,2026-07-07,Completed,8,John Doe\n"  # T1002 is Alice Paint
        
        csv_file = io.BytesIO(csv_data.encode('utf-8'))
        csv_file.name = 'attendance_cross_shop.csv'
        
        response = self.client.post(reverse('shophead_attendance_upload'), {
            'batch_name': 'Cross Shop Batch',
            'upload_year': '2026',
            'file': csv_file
        })
        
        # Should fail validation and redirect back with errors
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "belongs to Shop &#x27;Paint&#x27;, which is not assigned to you.")
        self.assertFalse(UploadBatch.objects.filter(title='Cross Shop Batch').exists())

    def test_user_attendance_upload_handles_missing_shop_safely(self):
        user = User.objects.create_user(username='plainuser', password='password')
        user.profile.role = 'User'
        user.profile.save()
        Employee.objects.create(name='No Shop Employee', t_number='T9999', employee_id='E9999', shop=None, grade_band='O3')

        self.client.login(username='plainuser', password='password')
        csv_file = SimpleUploadedFile(
            'attendance_missing_shop.csv',
            b'T_No,Employee_Name,PSA,Grade,Training_Name,Training_Date,Attendance_Status,Duration_Hours,Trainer_Name\nT9999,No Shop Employee,PSA1,Grade A,Quality Standards,2026-07-07,Completed,8,John Doe\n',
            content_type='text/csv'
        )

        response = self.client.post(reverse('user_attendance_upload'), {
            'batch_name': 'Missing Shop Upload',
            'upload_year': '2026',
            'file': csv_file,
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'not assigned to you')
        self.assertFalse(UploadBatch.objects.filter(title='Missing Shop Upload').exists())

    def test_upload_history_is_accessible_to_shophead(self):
        self.client.login(username='shophead', password='password')
        response = self.client.get(reverse('upload_history'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Upload History')

    def test_user_dashboard_excludes_quick_actions_card(self):
        self.client.login(username='employee', password='password')
        response = self.client.get(reverse('user_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Recent Uploads')
        self.assertContains(response, 'Notifications')
        self.assertNotContains(response, 'Quick Actions')

    def test_user_upload_pages_are_accessible(self):
        self.client.login(username='employee', password='password')

        response = self.client.get(reverse('user_tni_upload'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Upload Training Data')

        response = self.client.get(reverse('user_attendance_upload'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Attendance Upload')

    def test_regular_user_sidebar_hides_profile_links(self):
        self.client.login(username='employee', password='password')
        response = self.client.get(reverse('user_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'My Profile')
        self.assertNotContains(response, 'Change Password')

    def test_shophead_upload_pages_remain_accessible(self):
        self.client.login(username='shophead', password='password')
        response = self.client.get(reverse('shophead_tni_upload'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'TNI Data Upload')

        response = self.client.get(reverse('shophead_attendance_upload'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Attendance Upload')

    def test_report_generation_isolation(self):
        # Generate some completed employee training data to report
        batch = UploadBatch.objects.create(title="TNI Batch", approval_status='Approved')
        EmployeeTraining.objects.create(
            employee=self.emp_biw,
            training=self.training,
            status='Completed',
            upload_batch=batch
        )
        
        self.client.login(username='shophead', password='password')
        
        # Generate report, follow redirect to inspect messages if any
        response = self.client.get(reverse('shophead_report_generate') + "?format=pdf", follow=True)
        # Print messages in case of redirect/failure to help debug
        messages = [m.message for m in list(response.context['messages'])]
        print("MESSAGES FOUND:", messages)
        
        # Verify Report object generated is owned by shop_head
        report = Report.objects.filter(generated_by=self.shop_head).first()
        self.assertIsNotNone(report)
        self.assertEqual(report.report_type, 'Plant')
        self.assertEqual(report.export_format, 'PDF')
        
        # Verify IP is logged in Audit Log
        audit = SystemAuditLog.objects.filter(action='REPORT_GENERATE').first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.ip_address, '127.0.0.1')
