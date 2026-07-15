import json
import os
import tempfile
from datetime import date
from io import BytesIO
from unittest.mock import patch
from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone
from django.urls.exceptions import NoReverseMatch
from django.core.files import File
from django.core.files.base import ContentFile
import pandas as pd
from pandas import NaT
from openpyxl import Workbook, load_workbook
from dashboard.models import (
    PSA, Employee, Department, Shop, SubShop, TrainingProgram, 
    EmployeeTraining, Attendance, UploadBatch, FIC, CostCenter,
    Report, UploadedFile, TrainingAssignment, UploadAuditTrail, Notification
)
from dashboard.services import (
    _resolve_employee, parse_date, parse_float, get_report_data,
    log_upload_change, export_updated_upload_workbook
)
from dashboard.views import build_dashboard_metrics, _create_notification, _get_user_notifications


class NotificationDeliveryTests(TestCase):
    def test_user_sees_broadcast_selected_and_psa_notifications(self):
        sender = User.objects.create_user(username='notif-sender', password='secret123')
        user = User.objects.create_user(username='notif-user', password='secret123')
        other_user = User.objects.create_user(username='notif-other', password='secret123')
        psa = PSA.objects.create(name='PSA One')

        profile = user.profile
        profile.role = 'Shop Head'
        profile.assigned_psa = psa
        profile.save(update_fields=['role', 'assigned_psa'])

        _create_notification(
            sender=sender,
            user=None,
            title='Global Broadcast',
            message='All users receive this.',
            recipient_scope='all',
            notification_type=Notification.NotificationType.ANNOUNCEMENT,
            priority=Notification.Priority.HIGH,
        )
        _create_notification(
            sender=sender,
            user=None,
            title='Direct Assignment',
            message='Just for the selected user.',
            recipient_scope='selected',
            recipients=[user],
            notification_type=Notification.NotificationType.INFORMATION,
            priority=Notification.Priority.MEDIUM,
        )
        _create_notification(
            sender=sender,
            user=None,
            title='PSA Assignment',
            message='Only the PSA group should see this.',
            recipient_scope='psa',
            psa=psa,
            notification_type=Notification.NotificationType.TRAINING,
            priority=Notification.Priority.MEDIUM,
        )

        visible_titles = list(_get_user_notifications(user).values_list('title', flat=True))
        other_visible_titles = list(_get_user_notifications(other_user).values_list('title', flat=True))
        self.assertIn('Global Broadcast', visible_titles)
        self.assertIn('Direct Assignment', visible_titles)
        self.assertIn('PSA Assignment', visible_titles)
        self.assertNotIn('Direct Assignment', other_visible_titles)
        self.assertNotIn('PSA Assignment', other_visible_titles)


class PSAUploadTests(TestCase):
    def test_employee_list_page_includes_reset_filters_action(self):
        user = User.objects.create_superuser(username='tester', password='secret123')
        psa = PSA.objects.create(name='PSA Alpha')
        Employee.objects.create(name='Alpha Employee', t_number='T100', psa=psa)
        Employee.objects.create(name='Beta Employee', t_number='T200', psa=psa)

        self.client.force_login(user)
        response = self.client.get(reverse('employee_list'), {'q': 'Alpha', 'psa': psa.pk})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Reset Filters')
        self.assertContains(response, reverse('employee_list'))

    def test_employee_list_displays_extended_filters_and_columns(self):
        user = User.objects.create_superuser(username='tester3', password='secret123')
        dept = Department.objects.create(name='Production')
        psa = PSA.objects.create(name='PSA Extended')
        Employee.objects.create(name='Extended Employee', t_number='T400', psa=psa, department=dept, grade_band='A1')

        self.client.force_login(user)
        response = self.client.get(reverse('employee_list'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Department')
        self.assertContains(response, 'Training Status')
        self.assertContains(response, 'Attendance Status')
        self.assertContains(response, 'Upload Batch')
        self.assertContains(response, 'Upload Year')
        self.assertContains(response, 'Employee ID')
        self.assertContains(response, 'Phone Number')

    def test_employee_list_exposes_only_psas_from_uploaded_training_records(self):
        user = User.objects.create_superuser(username='tester2', password='secret123')
        batch = UploadBatch.objects.create(title='Batch PSA Filter', status=UploadBatch.STATUS_COMPLETED, upload_year=2026)
        training = TrainingProgram.objects.create(name='PSA Training', category='Technical', is_active=True)

        uploaded_psa = PSA.objects.create(name='Engine Shop')
        orphan_psa = PSA.objects.create(name='Legacy PSA')

        employee = Employee.objects.create(name='Uploaded Employee', t_number='T300', psa=uploaded_psa)
        EmployeeTraining.objects.create(
            employee=employee,
            training=training,
            upload_batch=batch,
            status='Completed',
            completion_percentage=100.0,
            is_manual=False,
        )
        Employee.objects.create(name='Orphan Employee', t_number='T301', psa=orphan_psa)

        self.client.force_login(user)
        response = self.client.get(reverse('employee_list'))

        self.assertEqual(response.status_code, 200)
        self.assertIn(uploaded_psa, response.context['psas'])
        self.assertNotIn(orphan_psa, response.context['psas'])

    def test_employee_list_populates_expanded_year_range_and_full_employee_choices(self):
        user = User.objects.create_superuser(username='tester4', password='secret123')
        shop = Shop.objects.create(name='Shop Filter Range')
        psa = PSA.objects.create(name='PSA Filter Range')
        department = Department.objects.create(name='Department Filter Range')
        visible_employee = Employee.objects.create(
            name='Visible Employee',
            t_number='T500',
            employee_id='E500',
            shop=shop,
            psa=psa,
            department=department,
        )
        unassigned_employee = Employee.objects.create(
            name='Unassigned Employee',
            t_number='T501',
            employee_id='E501',
            shop=None,
            psa=psa,
            department=department,
        )
        UploadBatch.objects.create(title='Batch 2025', status=UploadBatch.STATUS_COMPLETED, upload_year=2025)
        UploadBatch.objects.create(title='Batch 2040', status=UploadBatch.STATUS_COMPLETED, upload_year=2040)

        self.client.force_login(user)
        response = self.client.get(reverse('employee_list'))

        self.assertEqual(response.status_code, 200)
        self.assertIn('2025-26', response.context['upload_years'])
        self.assertIn('2040-41', response.context['upload_years'])
        employee_ids = [item['pk'] for item in response.context['employee_choices']]
        self.assertIn(visible_employee.pk, employee_ids)
        self.assertIn(unassigned_employee.pk, employee_ids)

    def test_dashboard_displays_live_kpis_without_removed_cards(self):
        user = User.objects.create_superuser(username='dashboardkpis', password='secret123')
        shop = Shop.objects.create(name='Dashboard Test Shop')
        psa = PSA.objects.create(name='Dashboard Test PSA')
        department = Department.objects.create(name='Dashboard Test Department')
        employee = Employee.objects.create(name='Dashboard KPI Employee', t_number='T600', employee_id='E600', shop=shop, psa=psa, department=department, grade_band='A1')
        training = TrainingProgram.objects.create(name='Dashboard KPI Training', category='Technical', is_active=True)
        EmployeeTraining.objects.create(employee=employee, training=training, status='Completed', completion_percentage=100.0, is_manual=False)

        self.client.force_login(user)
        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_employees'], 1)
        self.assertEqual(response.context['total_psas'], 1)
        self.assertEqual(response.context['total_trainings'], 1)
        self.assertEqual(response.context['completed_trainings'], 1)
        self.assertNotContains(response, 'Total Shops')
        self.assertNotContains(response, 'Total Grades')

    def test_dashboard_uses_live_data_when_no_shop_records_exist(self):
        user = User.objects.create_superuser(username='dashboardnoshops', password='secret123')
        psa = PSA.objects.create(name='No Shop PSA')
        employee = Employee.objects.create(name='No Shop Employee', t_number='T700', employee_id='E700', psa=psa)
        training = TrainingProgram.objects.create(name='No Shop Training', category='Technical', is_active=True)
        EmployeeTraining.objects.create(employee=employee, training=training, status='Pending', completion_percentage=0.0, is_manual=False)

        self.client.force_login(user)
        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_employees'], 1)
        self.assertEqual(response.context['total_psas'], 1)
        self.assertEqual(response.context['total_training_assignments'], 1)
        self.assertEqual(response.context['pending_trainings'], 1)
        self.assertEqual(json.loads(response.context['status_pie_values']), [0, 1, 0])

    def test_dashboard_exposes_clickable_kpi_links_and_financial_year_labels(self):
        user = User.objects.create_superuser(username='dashboardlinks', password='secret123')
        self.client.force_login(user)

        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertIn('financial_year_options', response.context)
        self.assertTrue(any(label == '2024-25' for _, label in response.context['financial_year_options']))
        self.assertContains(response, reverse('employee_list'))
        self.assertContains(response, reverse('training_list'))
        self.assertContains(response, reverse('attendance_list'))

    def test_employee_import_route_and_button_are_removed(self):
        user = User.objects.create_superuser(username='employeeimportcleanup', password='secret123')
        self.client.force_login(user)

        with self.assertRaises(NoReverseMatch):
            reverse('employee_import')

        response = self.client.get(reverse('employee_list'))
        self.assertNotContains(response, 'href="/employees/import/"')
        self.assertNotContains(response, '> Import<')

    def test_audit_route_is_removed(self):
        user = User.objects.create_superuser(username='auditviewer', password='secret123')
        self.client.force_login(user)

        with self.assertRaises(NoReverseMatch):
            reverse('audit_trail')

        response = self.client.get('/audit-trail/')

        self.assertEqual(response.status_code, 404)

    def test_attendance_upload_page_shows_metadata_fields_only(self):
        user = User.objects.create_superuser(username='attendee', password='secret123')

        self.client.force_login(user)
        upload_page_response = self.client.get(reverse('attendance_upload'))
        attendance_list_response = self.client.get(reverse('attendance_list'))

        self.assertEqual(upload_page_response.status_code, 200)
        self.assertContains(upload_page_response, 'Batch Name')
        self.assertContains(upload_page_response, 'Upload Year')
        self.assertContains(upload_page_response, 'Uploaded By')
        self.assertContains(upload_page_response, 'Upload Date')
        self.assertContains(attendance_list_response, 'Download Excel')
        self.assertNotContains(attendance_list_response, 'Batch Name')

    def test_report_generation_uses_live_filters_and_persists_history(self):
        user = User.objects.create_superuser(username='reportgen', password='secret123')
        shop = Shop.objects.create(name='Report Shop')
        other_shop = Shop.objects.create(name='Other Shop')
        psa = PSA.objects.create(name='Report PSA')
        department = Department.objects.create(name='Report Dept')
        employee = Employee.objects.create(name='Filtered Employee', t_number='T800', employee_id='E800', shop=shop, psa=psa, department=department, grade_band='A1')
        other_employee = Employee.objects.create(name='Other Employee', t_number='T801', employee_id='E801', shop=other_shop, psa=psa, department=department, grade_band='A2')
        batch = UploadBatch.objects.create(title='June Upload', status=UploadBatch.STATUS_COMPLETED, upload_year=2026)
        other_batch = UploadBatch.objects.create(title='July Upload', status=UploadBatch.STATUS_COMPLETED, upload_year=2027)
        training = TrainingProgram.objects.create(name='Safety Report Training', category='Safety', is_active=True)

        EmployeeTraining.objects.create(employee=employee, training=training, upload_batch=batch, status='Pending', completion_percentage=40.0, is_manual=False)
        EmployeeTraining.objects.create(employee=other_employee, training=training, upload_batch=other_batch, status='Completed', completion_percentage=100.0, is_manual=False)

        data = get_report_data(batch=batch.pk, upload_year=2026, shop=shop.pk, status='Pending')
        self.assertEqual(data['total_employees'], 1)
        self.assertEqual(data['pending_trainings'], 1)

        self.client.force_login(user)
        response = self.client.get(reverse('report_generate'), {
            'batch': batch.pk,
            'upload_year': 2026,
            'psa': psa.pk,
            'grade': 'A1',
            'employee': employee.pk,
            'training': training.pk,
            'status': 'Pending',
            'report_type': 'Summary',
            'format': 'pdf',
        })

        self.assertEqual(response.status_code, 302)
        report = Report.objects.latest('pk')
        self.assertEqual(report.report_type, 'Summary')
        self.assertEqual(report.export_format, 'PDF')
        self.assertEqual(report.record_count, 1)
        self.assertTrue(report.file_path)
        self.assertEqual(report.applied_filters['employee'], employee.pk)
        self.assertEqual(report.applied_filters['status'], 'Pending')
        self.assertIn('June Upload', report.title)
        self.assertTrue(report.description)

    def test_user_report_portal_uses_approved_data_and_all_filters(self):
        user = User.objects.create_user(username='userreportportal', password='secret123')
        shop = Shop.objects.create(name='User Portal Shop')
        psa = PSA.objects.create(name='User Portal PSA')
        department = Department.objects.create(name='User Portal Dept')
        employee = Employee.objects.create(name='User Portal Employee', t_number='T1001', employee_id='E1001', shop=shop, psa=psa, department=department, grade_band='A1')
        batch = UploadBatch.objects.create(title='Approved User Batch', status=UploadBatch.STATUS_COMPLETED, upload_year=2026, approval_status='Approved', upload_type='TNI')
        training = TrainingProgram.objects.create(name='User Portal Training', category='Technical', is_active=True)
        EmployeeTraining.objects.create(employee=employee, training=training, upload_batch=batch, status='Pending', completion_percentage=40.0, is_manual=False)
        Attendance.objects.create(employee=employee, training=training, upload_batch=batch, training_date=date(2026, 1, 10), attendance_status='Pending')

        self.client.force_login(user)
        response = self.client.get(reverse('user_report_list'))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['has_uploaded_data'])
        self.assertIn(batch, response.context['batches'])
        self.assertIn(training, response.context['trainings'])
        self.assertIn(psa, response.context['psas'])
        self.assertIn('A1', response.context['grades'])
        self.assertIn(employee, response.context['employees'])
        self.assertIn('Pending', response.context['status_choices'])

        generate_response = self.client.get(reverse('report_generate'), {
            'batch': batch.pk,
            'upload_year': 2026,
            'training': training.pk,
            'psa': psa.pk,
            'grade': 'A1',
            'employee': employee.pk,
            'status': 'Pending',
            'report_type': 'Summary',
            'format': 'pdf',
        })

        self.assertEqual(generate_response.status_code, 302)
        report = Report.objects.latest('pk')
        self.assertEqual(report.generated_by, user)
        self.assertEqual(report.applied_filters['batch'], batch.pk)
        self.assertEqual(report.applied_filters['status'], 'Pending')
        self.assertTrue(report.file_path)
        self.assertGreaterEqual(report.record_count, 1)

    def test_report_generation_with_no_matching_records_does_not_create_history(self):
        user = User.objects.create_superuser(username='reportempty', password='secret123')
        self.client.force_login(user)

        response = self.client.get(reverse('report_generate'), {
            'batch': 999999,
            'report_type': 'Summary',
            'format': 'pdf',
        }, follow=True)

        self.assertContains(response, 'No records found for the selected filters.')
        self.assertFalse(Report.objects.exists())

    def test_report_list_populates_dropdowns_from_database(self):
        user = User.objects.create_superuser(username='reportfilters', password='secret123')
        batch = UploadBatch.objects.create(title='Filter Batch', status=UploadBatch.STATUS_COMPLETED, upload_year=2026)
        training = TrainingProgram.objects.create(name='Filter Training', category='Technical', is_active=True)
        psa = PSA.objects.create(name='Filter PSA')
        employee = Employee.objects.create(name='Filter Employee', t_number='T900', employee_id='E900', psa=psa, grade_band='A1')
        Attendance.objects.create(employee=employee, training=training, upload_batch=batch, training_date=date(2026, 1, 10), attendance_status='Pending')
        TrainingAssignment.objects.create(training=training, batch=batch, assignment_type='Employee', assigned_employee=employee, status='Pending')

        self.client.force_login(user)
        response = self.client.get(reverse('report_list'))

        self.assertEqual(response.status_code, 200)
        self.assertIn(psa, response.context['psas'])
        self.assertIn('A1', response.context['grades'])
        self.assertIn(training, response.context['trainings'])
        self.assertIn(batch, response.context['batches'])
        self.assertTrue(any(year_value == 2026 for year_value, _ in response.context['upload_years']))
        self.assertIn(employee, response.context['employees'])
        self.assertIn('Pending', response.context['status_choices'])

    def test_report_download_serves_the_stored_file(self):
        user = User.objects.create_superuser(username='reportdownload', password='secret123')
        report = Report.objects.create(
            report_type='Summary',
            export_format='PDF',
            title='Stored Download',
            generated_by=user,
        )
        report.file_path.save('stored_report.pdf', ContentFile(b'%PDF-1.4\n% test pdf'), save=False)
        report.save()

        self.client.force_login(user)
        response = self.client.get(reverse('report_download', args=[report.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertIn(f'filename="tni_report_{report.pk}.pdf"', response['Content-Disposition'])

    def test_report_delete_removes_history_and_file(self):
        user = User.objects.create_superuser(username='reportdelete', password='secret123')
        report = Report.objects.create(
            report_type='Summary',
            export_format='PDF',
            title='Delete Me',
            generated_by=user,
        )
        report.file_path.save('delete_me.pdf', ContentFile(b'%PDF-1.4\n% test pdf'), save=False)
        report.save()

        self.client.force_login(user)
        response = self.client.post(reverse('delete_report', args=[report.pk]))

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Report.objects.filter(pk=report.pk).exists())
        self.assertFalse(report.file_path.storage.exists(report.file_path.name))

    def test_resolve_employee_creates_psa_from_psa_field(self):
        employee = _resolve_employee({
            't_number': 'T111',
            'name': 'Test Employee',
            'psa': 'PSA A',
        })

        self.assertIsNotNone(employee.psa)
        self.assertEqual(employee.psa.name, 'PSA A')
        self.assertEqual(PSA.objects.filter(name='PSA A').count(), 1)

    def test_resolve_employee_falls_back_from_shop_to_psa(self):
        employee = _resolve_employee({
            't_number': 'T112',
            'name': 'Test Employee B',
            'shop': 'PSA B',
        })

        self.assertIsNotNone(employee.psa)
        self.assertEqual(employee.psa.name, 'PSA B')
        self.assertEqual(PSA.objects.filter(name='PSA B').count(), 1)

    def test_get_or_create_lookup_ignores_empty_values(self):
        employee = _resolve_employee({
            't_number': 'T113',
            'name': 'Test Employee C',
            'psa': '',
        })

        self.assertIsNone(employee.psa)
        self.assertEqual(PSA.objects.count(), 0)

    def test_parse_date_returns_none_for_pandas_nat(self):
        from pandas import NaT

        self.assertIsNone(parse_date(NaT))

    def test_parse_float_returns_none_for_nan(self):
        self.assertIsNone(parse_float(float('nan')))

    def test_build_dashboard_metrics_ignores_orphaned_training_records(self):
        employee = Employee.objects.create(name='Orphaned Employee', t_number='T999')
        training = TrainingProgram.objects.create(name='Orphaned Training', category='Technical', is_active=True)
        EmployeeTraining.objects.create(
            employee=employee,
            training=training,
            status='Completed',
            completion_percentage=100.0,
            is_manual=False,
        )

        metrics = build_dashboard_metrics()

        self.assertEqual(metrics['total_employees'], 1)
        self.assertEqual(metrics['total_training_records'], 1)
        self.assertEqual(metrics['completed_trainings'], 1)

    def test_build_dashboard_metrics_uses_live_database_counts(self):
        shop = Shop.objects.create(name='Live Dashboard Shop')
        psa = PSA.objects.create(name='Live Dashboard PSA')
        department = Department.objects.create(name='Live Dashboard Department')
        employee = Employee.objects.create(name='Live Dashboard Employee', t_number='T500', employee_id='E500', shop=shop, psa=psa, department=department, grade_band='A1')
        training = TrainingProgram.objects.create(name='Live Dashboard Training', category='Technical', is_active=True)
        EmployeeTraining.objects.create(employee=employee, training=training, status='Completed', completion_percentage=100.0, is_manual=False)

        metrics = build_dashboard_metrics()

        self.assertEqual(metrics['total_employees'], 1)
        self.assertEqual(metrics['total_shops'], 1)
        self.assertEqual(metrics['total_psas'], 1)
        self.assertEqual(metrics['total_training_programs'], 1)
        self.assertEqual(metrics['completed_trainings'], 1)
        self.assertTrue(sum(metrics['status_pie_values']) > 0)

    def test_build_dashboard_metrics_filters_by_financial_year_using_record_dates(self):
        batch = UploadBatch.objects.create(title='FY Filter Test', status=UploadBatch.STATUS_COMPLETED, upload_year=2023)
        employee = Employee.objects.create(name='FY Filter Employee', t_number='T450')
        training = TrainingProgram.objects.create(name='FY Filter Training', category='Technical', is_active=True)
        EmployeeTraining.objects.create(
            employee=employee,
            training=training,
            upload_batch=batch,
            status='Pending',
            completion_percentage=0.0,
            due_date=date(2024, 12, 10),
            is_manual=False,
        )

        metrics = build_dashboard_metrics(from_year=2024, to_year=2024)

        self.assertEqual(metrics['total_training_assignments'], 1)
        self.assertEqual(metrics['pending_trainings'], 1)

    def test_build_dashboard_metrics_uses_live_training_statuses_after_attendance_updates(self):
        batch = UploadBatch.objects.create(title='Attendance KPI Test', status=UploadBatch.STATUS_COMPLETED, upload_year=2026)
        employee = Employee.objects.create(name='Attendance KPI Employee', t_number='T400')
        training = TrainingProgram.objects.create(name='Attendance KPI Training', category='Safety', is_active=True)
        EmployeeTraining.objects.create(
            employee=employee,
            training=training,
            upload_batch=batch,
            status='Pending',
            completion_percentage=0.0,
            is_manual=False,
        )

        df = pd.DataFrame([
            {
                'T_No': employee.t_number,
                'Employee_Name': employee.name,
                'Training_A - Target': 1,
                'Training_A - Actual': 1,
                'Training_A - Status': 'Completed',
            }
        ])

        with tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False) as tmp:
            df.to_excel(tmp.name, index=False)
            tmp.flush()
            tmp_file = tmp.name

        with open(tmp_file, 'rb') as f:
            UploadedFile.objects.create(
                batch=batch,
                original_name='attendance_kpi.xlsx',
                file=File(f, name='attendance_kpi.xlsx'),
                uploaded_by=None,
                record_count=len(df),
            )

        attendance = Attendance.objects.create(
            employee=employee,
            training=training,
            upload_batch=batch,
            training_date=timezone.now().date(),
            attendance_status='Pending',
            duration_hours=1.0,
            trainer_name='Trainer',
            location='Plant',
        )

        from .views import sync_attendance_to_training
        sync_attendance_to_training(attendance)

        metrics = build_dashboard_metrics(batch=batch)

        self.assertEqual(metrics['completed_trainings'], 0)
        self.assertEqual(metrics['pending_trainings'], 1)

        os.unlink(tmp_file)

    def test_build_dashboard_metrics_reads_blank_status_as_not_assigned(self):
        batch = UploadBatch.objects.create(title='Batch KPI Test', status=UploadBatch.STATUS_COMPLETED, upload_year=2026)

        df = pd.DataFrame([
            {
                'T_No': 'T101',
                'Personnel SubArea': 'PSA One',
                'Training A - Target': '',
                'Training A - Actual': '',
                'Training A - Status': 'Completed',
                'Training B - Target': '',
                'Training B - Actual': '',
                'Training B - Status': '',
            },
            {
                'T_No': 'T102',
                'Personnel SubArea': 'PSA Two',
                'Training A - Target': '',
                'Training A - Actual': '',
                'Training A - Status': 'Pending',
                'Training B - Target': '',
                'Training B - Actual': '',
                'Training B - Status': '',
            },
        ])

        with tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False) as tmp:
            df.to_excel(tmp.name, index=False)
            tmp.flush()
            tmp_file = tmp.name

        with open(tmp_file, 'rb') as f:
            uploaded = UploadedFile.objects.create(
                batch=batch,
                original_name='test_upload.xlsx',
                file=File(f, name='test_upload.xlsx'),
                uploaded_by=None,
                record_count=len(df),
            )

        metrics = build_dashboard_metrics(batch=batch)

        self.assertEqual(metrics['total_employees'], 2)
        self.assertEqual(metrics['total_training_programs'], 2)
        self.assertEqual(metrics['total_training_assignments'], 4)
        self.assertEqual(metrics['completed_trainings'], 1)
        self.assertEqual(metrics['pending_trainings'], 1)
        self.assertEqual(metrics['not_assigned_trainings'], 2)

        os.unlink(tmp_file)

    def test_build_dashboard_metrics_counts_non_completed_pending_statuses_as_not_assigned(self):
        batch = UploadBatch.objects.create(title='Batch Formula KPI Test', status=UploadBatch.STATUS_COMPLETED, upload_year=2026)

        df = pd.DataFrame([
            {
                'T_No': 'T201',
                'Personnel SubArea': 'PSA One',
                'Training A - Target': '',
                'Training A - Actual': '',
                'Training A - Status': 'Completed',
            },
            {
                'T_No': 'T202',
                'Personnel SubArea': 'PSA Two',
                'Training A - Target': '',
                'Training A - Actual': '',
                'Training A - Status': 'Pending',
            },
            {
                'T_No': 'T203',
                'Personnel SubArea': 'PSA Three',
                'Training A - Target': '',
                'Training A - Actual': '',
                'Training A - Status': 'Flagged',
            },
            {
                'T_No': 'T204',
                'Personnel SubArea': 'PSA Four',
                'Training A - Target': '',
                'Training A - Actual': '',
                'Training A - Status': 'Overdue',
            },
        ])

        with tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False) as tmp:
            df.to_excel(tmp.name, index=False)
            tmp.flush()
            tmp_file = tmp.name

        with open(tmp_file, 'rb') as f:
            UploadedFile.objects.create(
                batch=batch,
                original_name='formula_test_upload.xlsx',
                file=File(f, name='formula_test_upload.xlsx'),
                uploaded_by=None,
                record_count=len(df),
            )

        metrics = build_dashboard_metrics(batch=batch)

        self.assertEqual(metrics['total_training_assignments'], 4)
        self.assertEqual(metrics['completed_trainings'], 1)
        self.assertEqual(metrics['pending_trainings'], 1)
        self.assertEqual(metrics['not_assigned_trainings'], 2)

        os.unlink(tmp_file)

    def test_upload_preview_displays_workbook_sheets(self):
        user = User.objects.create_superuser(username='previewer', password='secret123')
        self.client.force_login(user)

        batch = UploadBatch.objects.create(title='Preview Batch', status=UploadBatch.STATUS_COMPLETED)
        df1 = pd.DataFrame({'A': [1, 2], 'B': ['x', 'y']})
        df2 = pd.DataFrame({'C': ['foo', 'bar'], 'D': [3.5, 4.5]})

        with tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False) as tmp:
            with pd.ExcelWriter(tmp.name, engine='openpyxl') as writer:
                df1.to_excel(writer, sheet_name='Sheet1', index=False)
                df2.to_excel(writer, sheet_name='Sheet2', index=False)
            tmp.flush()
            tmp_file = tmp.name

        with open(tmp_file, 'rb') as f:
            uploaded = UploadedFile.objects.create(
                batch=batch,
                original_name='test_upload.xlsx',
                file=File(f, name='test_upload.xlsx'),
                uploaded_by=user,
                record_count=4,
            )

        response = self.client.get(reverse('upload_preview', args=[batch.pk, uploaded.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Sheet1')
        self.assertContains(response, 'Sheet2')
        self.assertContains(response, '1')
        self.assertContains(response, 'foo')

        os.unlink(tmp_file)

    def test_attendance_update_saves_status_with_csrf_cookie(self):
        user = User.objects.create_superuser(username='attendanceupdate', password='secret123')
        employee = Employee.objects.create(name='Attendance User', t_number='T777')
        training = TrainingProgram.objects.create(name='Attendance Training', category='Safety', is_active=True)
        attendance = Attendance.objects.create(
            employee=employee,
            training=training,
            training_date=timezone.now().date(),
            attendance_status='Pending',
            duration_hours=1.0,
            trainer_name='Old Trainer',
            location='Old Location',
        )

        client = Client(HTTP_HOST='localhost')
        client.force_login(user)
        list_response = client.get(reverse('attendance_list'))
        self.assertEqual(list_response.status_code, 200)
        csrf_cookie = list_response.cookies.get('csrftoken')
        self.assertIsNotNone(csrf_cookie)

        response = client.post(
            reverse('attendance_update', args=[attendance.pk]),
            data=json.dumps({
                'attendance_status': 'Completed',
                'duration_hours': 2.5,
                'trainer_name': 'New Trainer',
                'location': 'New Location',
            }),
            content_type='application/json',
            HTTP_X_CSRFTOKEN=csrf_cookie.value,
        )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content.decode())
        self.assertTrue(payload['success'])
        attendance.refresh_from_db()
        self.assertEqual(attendance.attendance_status, 'Completed')
        self.assertEqual(attendance.duration_hours, 2.5)
        self.assertEqual(attendance.trainer_name, 'New Trainer')
        self.assertEqual(attendance.location, 'New Location')

    def test_download_updated_excel_returns_latest_batch_state(self):
        user = User.objects.create_superuser(username='downloaduser', password='secret123')
        self.client.force_login(user)

        batch = UploadBatch.objects.create(title='Download Batch', status=UploadBatch.STATUS_COMPLETED)
        employee = Employee.objects.create(name='Download Employee', t_number='T500')
        training = TrainingProgram.objects.create(name='Download Training', category='Safety', is_active=True)
        EmployeeTraining.objects.create(
            employee=employee,
            training=training,
            upload_batch=batch,
            status='Completed',
            completion_percentage=100.0,
            is_manual=False,
        )

        with tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False) as tmp:
            df = pd.DataFrame({'A': [1]})
            df.to_excel(tmp.name, index=False)
            tmp.flush()
            tmp_file = tmp.name

        with open(tmp_file, 'rb') as f:
            uploaded = UploadedFile.objects.create(
                batch=batch,
                original_name='download_upload.xlsx',
                file=File(f, name='download_upload.xlsx'),
                uploaded_by=user,
                record_count=1,
            )

        response = self.client.get(reverse('download_updated_excel', args=[batch.pk, uploaded.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', response['Content-Type'])
        self.assertIn('attachment;', response['Content-Disposition'])
        self.assertIn('download_upload.xlsx', response['Content-Disposition'])

        workbook_sheets = pd.read_excel(BytesIO(response.content), sheet_name=None)
        self.assertEqual(list(workbook_sheets.keys()), ['Sheet1'])
        self.assertNotIn('Training Records', workbook_sheets)
        self.assertNotIn('Employees', workbook_sheets)
        self.assertNotIn('Change Log', workbook_sheets)

        os.unlink(tmp_file)

    def test_export_updated_upload_workbook_preserves_original_and_highlights_changes(self):
        batch = UploadBatch.objects.create(title='Workbook Export Test', status=UploadBatch.STATUS_COMPLETED)

        workbook_path = tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False).name
        wb = Workbook()
        ws = wb.active
        ws.title = 'Training Records'
        ws['A1'] = 'Employee'
        ws['B1'] = 'Status'
        ws['A2'] = 'Amit'
        ws['B2'] = 'Pending'
        wb.save(workbook_path)

        with open(workbook_path, 'rb') as f:
            uploaded = UploadedFile.objects.create(
                batch=batch,
                original_name='source.xlsx',
                file=File(f, name='source.xlsx'),
                uploaded_by=None,
                record_count=1,
            )

        UploadAuditTrail.objects.create(
            batch=batch,
            uploaded_file=uploaded,
            employee_name='Amit',
            employee_reference='T100',
            sheet_name='Training Records',
            field_name='Status',
            old_value='Pending',
            new_value='Completed',
            updated_by='admin',
            updated_on=timezone.now(),
        )

        excel_bytes = export_updated_upload_workbook(batch, uploaded)
        workbook = load_workbook(filename=BytesIO(excel_bytes))

        self.assertEqual(workbook.sheetnames[0], 'Training Records')
        self.assertEqual(workbook['Training Records']['B2'].value, 'Completed')
        self.assertEqual(workbook['Training Records']['B2'].fill.fgColor.rgb, '00FFFFCC')
        self.assertEqual(len(workbook.sheetnames), 1)
        self.assertEqual(workbook['Training Records']['A1'].value, 'Employee')
        self.assertEqual(workbook['Training Records']['A2'].value, 'Amit')

        os.unlink(workbook_path)

    def test_upload_batch_deletion_removes_training_records(self):
        batch = UploadBatch.objects.create(title='Batch Delete Test', status=UploadBatch.STATUS_COMPLETED)
        employee = Employee.objects.create(name='Batch Employee', t_number='T998')
        training = TrainingProgram.objects.create(name='Batch Training', category='Safety', is_active=True)
        EmployeeTraining.objects.create(
            employee=employee,
            training=training,
            upload_batch=batch,
            status='Pending',
            completion_percentage=0.0,
            is_manual=False,
        )

        batch.delete()
        self.assertEqual(EmployeeTraining.objects.count(), 0)

    def test_upload_batch_deletion_removes_attendance_and_audit_records(self):
        batch = UploadBatch.objects.create(title='Batch Cleanup Test', status=UploadBatch.STATUS_COMPLETED)
        employee = Employee.objects.create(name='Cleanup Employee', t_number='T999')
        training = TrainingProgram.objects.create(name='Cleanup Training', category='Safety', is_active=True)

        EmployeeTraining.objects.create(
            employee=employee,
            training=training,
            upload_batch=batch,
            status='Completed',
            completion_percentage=100.0,
            is_manual=False,
        )
        attendance = Attendance.objects.create(
            employee=employee,
            training=training,
            training_date=timezone.now().date(),
            attendance_status='Completed',
            duration_hours=2.0,
            trainer_name='Trainer',
            location='Floor 1',
            upload_batch=batch,
        )
        UploadAuditTrail.objects.create(
            batch=batch,
            employee=employee,
            employee_name=employee.name,
            employee_reference=employee.t_number,
            field_name='status',
            old_value='Pending',
            new_value='Completed',
            updated_by='tester',
            updated_on=timezone.now(),
        )

        batch.delete()

        self.assertEqual(Attendance.objects.count(), 0)
        self.assertEqual(UploadAuditTrail.objects.count(), 0)
        self.assertFalse(Attendance.objects.filter(pk=attendance.pk).exists())

    def test_attendance_list_excludes_records_without_upload_batch(self):
        user = User.objects.create_superuser(username='attendanceviewer', password='secret123')
        self.client.force_login(user)

        batch = UploadBatch.objects.create(title='Visible Batch', status=UploadBatch.STATUS_COMPLETED)
        employee = Employee.objects.create(name='Visible Employee', t_number='T777')
        training = TrainingProgram.objects.create(name='Visible Training', category='Safety', is_active=True)
        visible_attendance = Attendance.objects.create(
            employee=employee,
            training=training,
            training_date=timezone.now().date(),
            attendance_status='Completed',
            duration_hours=2.0,
            trainer_name='Trainer',
            location='Floor 1',
            upload_batch=batch,
        )
        Attendance.objects.create(
            employee=employee,
            training=training,
            training_date=timezone.now().date() - timezone.timedelta(days=1),
            attendance_status='Pending',
            duration_hours=1.0,
            trainer_name='Trainer',
            location='Floor 2',
        )

        response = self.client.get(reverse('attendance_list'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['attendance']), [visible_attendance])
        self.assertEqual(response.context['completed_count'], 1)
        self.assertEqual(response.context['pending_count'], 0)

    def test_log_upload_change_falls_back_to_t_number_when_employee_id_missing(self):
        batch = UploadBatch.objects.create(title='Audit Batch', status=UploadBatch.STATUS_COMPLETED)
        uploaded_file = UploadedFile.objects.create(
            batch=batch,
            original_name='audit.xlsx',
            file=File(BytesIO(b'placeholder'), name='audit.xlsx'),
        )
        employee = Employee.objects.create(name='Audit Employee', t_number='T888')

        audit_entry = log_upload_change(
            batch=batch,
            uploaded_file=uploaded_file,
            employee=employee,
            sheet_name='Attendance',
            field_name='Status',
            old_value='Pending',
            new_value='Completed',
            updated_by='tester',
            employee_id='',
            employee_name=employee.name,
        )

        self.assertIsNotNone(audit_entry)
        self.assertEqual(audit_entry.employee_reference, 'T888')


class MasterWorkbookSynchronizationTests(TestCase):
    def setUp(self):
        import openpyxl
        self.user = User.objects.create_superuser(username='sync_test_user', password='password123')
        self.client.login(username='sync_test_user', password='password123')
        
        self.batch = UploadBatch.objects.create(title='TNI Batch', status=UploadBatch.STATUS_COMPLETED)
        
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'Training Records'
        ws['A1'] = 'T. No'
        ws['B1'] = 'Complete name'
        ws['C1'] = 'Test Training Status'
        ws['D1'] = 'Test Training Actual'
        
        ws['A2'] = 'T900'
        ws['B2'] = 'Sync Employee'
        ws['C2'] = 'Pending'
        ws['D2'] = ''
        
        file_io = BytesIO()
        wb.save(file_io)
        file_io.seek(0)
        
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.uploaded_file = UploadedFile.objects.create(
            batch=self.batch,
            original_name='sync_tni.xlsx',
            file=SimpleUploadedFile('sync_tni.xlsx', file_io.read(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
        )
        
        self.employee = Employee.objects.create(
            name='Sync Employee',
            t_number='T900',
            employee_id='E900',
        )
        self.training = TrainingProgram.objects.create(
            name='Test Training',
            is_active=True,
        )
        self.et = EmployeeTraining.objects.create(
            employee=self.employee,
            training=self.training,
            status='Pending',
            upload_batch=self.batch,
        )

    def test_sync_employee_edit_updates_excel_on_disk(self):
        import openpyxl
        response = self.client.post(reverse('employee_edit', args=[self.employee.pk]), {
            't_number': 'T900',
            'name': 'Sync Employee Updated',
            'training_records-TOTAL_FORMS': '1',
            'training_records-INITIAL_FORMS': '1',
            'training_records-MIN_NUM_FORMS': '0',
            'training_records-MAX_NUM_FORMS': '1000',
            'training_records-0-id': str(self.et.pk),
            'training_records-0-employee': str(self.employee.pk),
            'training_records-0-training': str(self.training.pk),
            'training_records-0-status': 'Completed',
            'training_records-0-target': '1.0',
            'training_records-0-actual': '1.0',
        }, follow=True)
        
        self.assertEqual(response.status_code, 200)
        
        workbook_path = self.uploaded_file.file.path
        wb = openpyxl.load_workbook(workbook_path)
        ws = wb['Training Records']
        
        self.assertEqual(ws['B2'].value, 'Sync Employee Updated')
        self.assertEqual(ws['B2'].fill.fgColor.rgb, '00FFFFCC')
        
        self.assertEqual(ws['C2'].value, 'Completed')
        self.assertEqual(ws['C2'].fill.fgColor.rgb, '00FFFFCC')

    def test_sync_attendance_upload_updates_excel_on_disk(self):
        df = pd.DataFrame([
            {
                'T_No': 'T900',
                'Employee_Name': 'Sync Employee',
                'PSA': 'PSA1',
                'Grade': 'A1',
                'Training_Name': 'Test Training',
                'Training_Date': '2026-06-01',
                'Attendance_Status': 'Present',
                'Duration_Hours': 5,
                'Trainer_Name': 'Coach'
            }
        ])
        from django.core.files.uploadedfile import SimpleUploadedFile
        file_bytes = BytesIO()
        df.to_excel(file_bytes, index=False)
        file_bytes.seek(0)
        upload_file = SimpleUploadedFile('attend_sync.xlsx', file_bytes.read(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        response = self.client.post(reverse('attendance_upload'), {
            'file': upload_file,
            'batch_name': 'AttendBatch',
            'upload_year': 2026
        })
        self.assertEqual(response.status_code, 302)

        workbook_path = self.uploaded_file.file.path
        import openpyxl
        wb = openpyxl.load_workbook(workbook_path)
        ws = wb['Training Records']
        
        self.assertEqual(ws['C2'].value, 'Completed')
        self.assertEqual(ws['C2'].fill.fgColor.rgb, '00FFFFCC')
        self.assertEqual(ws['D2'].value, '2026-06-01')
        self.assertEqual(ws['D2'].fill.fgColor.rgb, '00FFFFCC')

