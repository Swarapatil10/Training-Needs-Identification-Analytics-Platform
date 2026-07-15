from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.urls import reverse
from django.urls.exceptions import NoReverseMatch
from users.models import UserProfile, EmailTemplate, SecurityAlertLog
from users.forms import UserResetPasswordForm, UserCreateForm
from dashboard.models import Notification, UploadBatch, Attendance, Shop, Employee, TrainingProgram, EmployeeTraining
from django.core import mail

class UserManagementAndPortalTests(TestCase):
    def setUp(self):
        self.client = Client()
        # Create Admin user
        self.admin_user = User.objects.create_superuser(
            username='adminuser',
            password='adminpassword',
            email='admin@tata.com'
        )
        self.admin_user.profile.role = 'Admin'
        self.admin_user.profile.save()

        # Create normal user
        self.shop_head = User.objects.create_user(
            username='shophead',
            password='password123',
            email='shophead@tata.com'
        )
        self.shop_head.profile.role = 'User'
        self.shop_head.profile.save()

    def test_admin_and_shop_head_login_redirect_to_role_dashboards(self):
        admin_response = self.client.post(reverse('login'), {
            'username': 'adminuser',
            'password': 'adminpassword',
            'login_type': 'Admin'
        })
        self.assertEqual(admin_response.status_code, 302)
        self.assertEqual(admin_response.url, reverse('dashboard'))

        self.client.logout()

        shop_head_response = self.client.post(reverse('login'), {
            'username': 'shophead',
            'password': 'password123',
            'login_type': 'User'
        })
        self.assertEqual(shop_head_response.status_code, 302)
        self.assertEqual(shop_head_response.url, reverse('user_dashboard'))

    def test_password_reset_form_rejects_weak_password(self):
        form = UserResetPasswordForm({'password': 'weak', 'confirm_password': 'weak'})
        self.assertFalse(form.is_valid())
        self.assertIn('password', form.errors)

    def test_create_user_form_does_not_include_assigned_shops_field(self):
        form = UserCreateForm()
        self.assertNotIn('assigned_shops', form.fields)
        self.assertIn('assigned_psa', form.fields)

    def test_file_management_route_is_removed(self):
        with self.assertRaises(NoReverseMatch):
            reverse('file_list')

    def test_locked_account_lockout(self):
        # Lock user account
        self.shop_head.profile.is_locked = True
        self.shop_head.profile.save()

        # Attempt to login
        response = self.client.post(reverse('login'), {
            'username': 'shophead',
            'password': 'password123'
        })
        # Check error message on page
        self.assertContains(response, 'Your account has been locked')

        # Check that SecurityAlertLog is recorded
        alerts = SecurityAlertLog.objects.filter(username='shophead')
        self.assertEqual(alerts.count(), 1)
        self.assertEqual(alerts[0].reason, 'Locked account login attempt')

        # Check warning Notification created for Admin
        admin_notifications = Notification.objects.filter(user__isnull=True, title="Locked Account Login Attempt")
        self.assertEqual(admin_notifications.count(), 1)

    def test_failed_login_alert(self):
        # Attempt login with invalid password
        response = self.client.post(reverse('login'), {
            'username': 'shophead',
            'password': 'wrongpassword'
        })
        self.assertContains(response, 'Invalid username or password')

        # Check SecurityAlertLog
        alerts = SecurityAlertLog.objects.filter(username='shophead', reason='Invalid username or password')
        self.assertEqual(alerts.count(), 1)

    def test_email_template_seeding(self):
        # Get Welcome Email template (which seeds automatically if not exists)
        template = EmailTemplate.get_template('Welcome Email')
        self.assertIsNotNone(template)
        self.assertEqual(template.template_type, 'Welcome Email')
        self.assertTrue('Welcome' in template.subject)

    def test_welcome_email_on_user_creation(self):
        self.client.login(username='adminuser', password='adminpassword')
        
        # Post to user_create
        response = self.client.post(reverse('user_create'), {
            'username': 'newemp',
            'email': 'newemp@tata.com',
            'first_name': 'New',
            'last_name': 'Employee',
            'role': 'User',
            'password': 'tempPassWord123',
            'confirm_password': 'tempPassWord123',
            'is_active': True,
        })
        
        # Verify redirect to user_list
        self.assertEqual(response.status_code, 302)
        
        # Verify user created
        new_user = User.objects.get(username='newemp')
        self.assertEqual(new_user.email, 'newemp@tata.com')
        self.assertEqual(new_user.profile.role, 'User')

        # Verify welcome email sent
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['newemp@tata.com'])
        self.assertTrue('Welcome' in mail.outbox[0].subject)

    def test_activation_toggle_sends_email_and_notification(self):
        self.client.login(username='adminuser', password='adminpassword')
        self.shop_head.is_active = False
        self.shop_head.save(update_fields=['is_active'])

        response = self.client.post(reverse('user_toggle_active', args=[self.shop_head.pk]))

        self.assertEqual(response.status_code, 302)
        self.shop_head.refresh_from_db()
        self.assertTrue(self.shop_head.is_active)
        self.assertTrue(Notification.objects.filter(user=self.shop_head, title='Account Activated').exists())
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('activated', mail.outbox[0].subject.lower())

    def test_forgot_password_shows_hr_contact_message(self):
        response = self.client.post(reverse('forgot_password') + '?type=user', {
            'username': 'shophead',
            'email': 'shophead@tata.com',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Please contact the HR Administrator to reset your password.')
        self.assertContains(response, 'Back to Login')
        self.assertFalse(Notification.objects.filter(title='Password Reset Request').exists())
        self.assertFalse(SecurityAlertLog.objects.filter(reason='Password reset request (User Portal)').exists())

    def test_admin_reset_password_forces_password_change(self):
        self.client.login(username='adminuser', password='adminpassword')

        response = self.client.post(reverse('user_reset_password', args=[self.shop_head.pk]), {
            'password': 'TempoPass123',
            'confirm_password': 'TempoPass123',
        })

        self.assertEqual(response.status_code, 302)
        self.shop_head.refresh_from_db()
        self.assertTrue(self.shop_head.check_password('TempoPass123'))
        self.assertTrue(self.shop_head.profile.must_change_password)
        self.assertFalse(self.shop_head.profile.is_locked)
        self.assertEqual(self.shop_head.profile.failed_login_count, 0)

    def test_attendance_approval_workflow(self):
        # Create necessary domain models
        shop = Shop.objects.create(name='BIW')
        employee = Employee.objects.create(
            name='Test Worker',
            t_number='T12345',
            employee_id='E999',
            shop=shop
        )
        training = TrainingProgram.objects.create(name='Safety First', is_active=True)

        # Log in shop head
        self.client.login(username='shophead', password='password123')
        # Assign shophead to BIW shop to allow upload
        self.shop_head.profile.assigned_shops.add(shop)

        # Create a pending upload batch
        batch = UploadBatch.objects.create(
            title='Shop Head Upload',
            created_by=self.shop_head,
            status='Completed',
            approval_status='Pending',
            total_records=1
        )
        att = Attendance.objects.create(
            employee=employee,
            training=training,
            training_date='2026-07-07',
            attendance_status='Completed',
            duration_hours=8.0,
            upload_batch=batch,
            approval_status='Pending'
        )

        # Check that EmployeeTraining is NOT created or completed yet
        et_exists = EmployeeTraining.objects.filter(employee=employee, training=training).exists()
        self.assertFalse(et_exists)

        # Log in Admin to approve
        self.client.login(username='adminuser', password='adminpassword')
        approve_response = self.client.post(reverse('approve_upload', args=[batch.pk]))
        self.assertEqual(approve_response.status_code, 302)

        # Check status updated to Approved
        batch.refresh_from_db()
        self.assertEqual(batch.approval_status, 'Approved')

        # Check EmployeeTraining is now created and completed
        et = EmployeeTraining.objects.get(employee=employee, training=training)
        self.assertEqual(et.status, 'Completed')

        # Verify rejection deletes attendance records
        batch2 = UploadBatch.objects.create(
            title='Shop Head Upload 2',
            created_by=self.shop_head,
            status='Completed',
            approval_status='Pending',
            total_records=1
        )
        att2 = Attendance.objects.create(
            employee=employee,
            training=training,
            training_date='2026-07-08',
            attendance_status='Completed',
            duration_hours=8.0,
            upload_batch=batch2,
            approval_status='Pending'
        )
        
        reject_response = self.client.post(reverse('reject_upload', args=[batch2.pk]), {'remarks': 'Incorrect training date'})
        self.assertEqual(reject_response.status_code, 302)
        
        batch2.refresh_from_db()
        self.assertEqual(batch2.approval_status, 'Rejected')
        self.assertEqual(batch2.remarks, 'Incorrect training date')
        
        # Verify attendance record was deleted
        self.assertFalse(Attendance.objects.filter(pk=att2.pk).exists())
