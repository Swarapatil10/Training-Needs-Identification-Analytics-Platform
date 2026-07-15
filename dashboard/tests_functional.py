import io
import os
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth.models import User
import pandas as pd
from .models import Shop, SubShop, Employee, TrainingProgram, EmployeeTraining, UploadBatch, UploadedFile, Attendance, Report
from .services import get_report_data


class EndToEndFunctionalTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_superuser(username='admin', password='pass1234')
        self.client.login(username='admin', password='pass1234')

    def test_shop_subshop_employee_hierarchy_and_delete(self):
        shop = Shop.objects.create(name='Test Shop', description='desc')
        subshop = SubShop.objects.create(shop=shop, name='Test SubShop', description='desc')
        employee = Employee.objects.create(name='John Doe', employee_id='E001', t_number='T001', shop=shop, subshop=subshop)

        resp = self.client.get(reverse('shop_detail', args=[shop.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Test Shop')
        self.assertContains(resp, 'Test SubShop')

        resp = self.client.get(reverse('employee_detail', args=[employee.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'John Doe')

        resp = self.client.post(reverse('shop_delete', args=[shop.pk]))
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Shop.objects.filter(pk=shop.pk).exists())

    def test_training_create_and_edit(self):
        resp = self.client.post(reverse('training_create'), {
            'name': 'Safety Training 101',
            'category': 'Safety',
            'description': 'Introductory safety training for new hires.',
            'duration_hours': 4,
            'validity_period': 365,
            'is_active': 'on',
        })
        self.assertEqual(resp.status_code, 302)
        training = TrainingProgram.objects.get(name='Safety Training 101')
        self.assertEqual(training.category, 'Safety')
        self.assertEqual(training.duration_hours, 4)
        self.assertEqual(training.validity_period, 365)

        resp = self.client.post(reverse('training_edit', args=[training.pk]), {
            'name': 'Safety Training 101 Revised',
            'category': 'Safety',
            'description': 'Updated description.',
            'duration_hours': 5,
            'validity_period': 365,
            'is_active': 'on',
        })
        self.assertEqual(resp.status_code, 302)
        training.refresh_from_db()
        self.assertEqual(training.name, 'Safety Training 101 Revised')
        self.assertEqual(training.duration_hours, 5)

    def test_upload_workflow_and_database(self):
        # create sample upload file with employee and training fields
        df = pd.DataFrame([
            {
                'Employee ID': 'E101',
                'T Number': 'T101',
                'Employee Name': 'Upload User',
                'Shop': 'Upload Shop',
                'SubShop': 'Upload SubShop',
                'Training A - Target': 10,
                'Training A - Actual': 8,
                'Training A - Status': 'Completed',
            }
        ])
        file_bytes = io.BytesIO()
        df.to_excel(file_bytes, index=False)
        file_bytes.seek(0)
        upload_file = SimpleUploadedFile('upload.xlsx', file_bytes.read(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        resp = self.client.post(reverse('upload_file'), {'original_name': 'Batch1', 'file': upload_file, 'upload_year': '2025-26'}, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Upload History')

        batch = UploadBatch.objects.get(title='Batch1')
        uploaded_file = batch.uploaded_files.first()
        self.assertIsNotNone(uploaded_file)

        batch.refresh_from_db()
        self.assertEqual(batch.status, UploadBatch.STATUS_COMPLETED)
        self.assertTrue(Employee.objects.filter(employee_id='E101').exists())
        self.assertTrue(TrainingProgram.objects.filter(name='Training A').exists())
        self.assertTrue(EmployeeTraining.objects.filter(employee__employee_id='E101', training__name='Training A').exists())

    def test_report_export_formats(self):
        resp = self.client.get(reverse('export_employees_report') + '?format=csv')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'text/csv')

        resp = self.client.get(reverse('export_employees_report') + '?format=xlsx')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', resp['Content-Type'])

        resp = self.client.get(reverse('export_employees_report') + '?format=pdf')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')

    def test_attendance_upload_and_status_update(self):
        shop = Shop.objects.create(name='Attend Shop', description='desc')
        subshop = SubShop.objects.create(shop=shop, name='Attend Sub', description='desc')
        employee = Employee.objects.create(name='Attend User', employee_id='E201', t_number='T201', shop=shop, subshop=subshop)
        training = TrainingProgram.objects.create(name='Attend Training', is_active=True)
        EmployeeTraining.objects.create(employee=employee, training=training, status='Pending')

        df = pd.DataFrame([
            {
                'T_No': 'T201',
                'Employee_Name': 'Attend User',
                'PSA': 'PSA1',
                'Grade': 'A1',
                'Training_Name': 'Attend Training',
                'Training_Date': '2026-06-01',
                'Attendance_Status': 'Present',
                'Duration_Hours': 5,
                'Trainer_Name': 'Coach'
            }
        ])
        file_bytes = io.BytesIO()
        df.to_excel(file_bytes, index=False)
        file_bytes.seek(0)
        upload_file = SimpleUploadedFile('attend.xlsx', file_bytes.read(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        resp = self.client.post(reverse('attendance_upload'), {'file': upload_file, 'batch_name': 'AttendBatch', 'upload_year': 2026})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Attendance.objects.filter(employee=employee, training=training).exists())
        training_record = EmployeeTraining.objects.get(employee=employee, training=training)
        self.assertEqual(training_record.status, 'Completed')

    def test_analytics_and_tni_pages(self):
        shop = Shop.objects.create(name='Analytic Shop', description='desc')
        subshop = SubShop.objects.create(shop=shop, name='Analytic SubShop', description='desc')
        employee = Employee.objects.create(name='Analytic User', employee_id='E301', t_number='T301', shop=shop, subshop=subshop)
        training = TrainingProgram.objects.create(name='Analytic Training', is_active=True)
        EmployeeTraining.objects.create(employee=employee, training=training, status='Completed')

        resp = self.client.get(reverse('analytics'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Analytics')
        self.assertContains(resp, 'Completed')

        resp = self.client.get(reverse('analytics_shop', args=[shop.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, shop.name)

        resp = self.client.get(reverse('analytics_subshop', args=[subshop.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, subshop.name)

        resp = self.client.get(reverse('analytics_employee', args=[employee.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, employee.name)

    def test_report_generation_respects_filters(self):
        batch_a = UploadBatch.objects.create(title='Batch A', status=UploadBatch.STATUS_COMPLETED, upload_year=2025)
        batch_b = UploadBatch.objects.create(title='Batch B', status=UploadBatch.STATUS_COMPLETED, upload_year=2026)
        shop = Shop.objects.create(name='Filter Shop', description='desc')
        subshop = SubShop.objects.create(shop=shop, name='Filter SubShop', description='desc')
        employee_one = Employee.objects.create(name='Filter One', employee_id='E401', t_number='T401', shop=shop, subshop=subshop)
        employee_two = Employee.objects.create(name='Filter Two', employee_id='E402', t_number='T402', shop=shop, subshop=subshop)
        training = TrainingProgram.objects.create(name='Safety Filter Training', category='Safety', is_active=True)

        EmployeeTraining.objects.create(employee=employee_one, training=training, upload_batch=batch_a, status='Completed', completion_percentage=100.0)
        EmployeeTraining.objects.create(employee=employee_two, training=training, upload_batch=batch_b, status='Pending', completion_percentage=50.0)

        data = get_report_data(batch=batch_a, status='Completed')

        self.assertEqual(data['completed_trainings'], 1)
        self.assertEqual(data['pending_trainings'], 0)
        self.assertEqual(data['total_employees'], 1)

    def test_report_delete_ajax(self):
        report = Report.objects.create(report_type='Plant', export_format='CSV', title='Delete Test', generated_by=self.user)
        resp = self.client.post(reverse('delete_report', args=[report.pk]), HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp.status_code, 200)
        self.assertJSONEqual(resp.content, {'success': True})
        self.assertFalse(Report.objects.filter(pk=report.pk).exists())

    def test_redesigned_report_workflow(self):
        # 1. No data uploaded scenario
        resp = self.client.get(reverse('report_generate') + '?format=pdf')
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Report.objects.exists())
        
        # 2. Upload some batch data
        batch = UploadBatch.objects.create(title='Batch A', status=UploadBatch.STATUS_COMPLETED)
        shop = Shop.objects.create(name='Test Shop', description='desc')
        subshop = SubShop.objects.create(shop=shop, name='Test SubShop', description='desc')
        employee = Employee.objects.create(name='John Doe', employee_id='E001', t_number='T001', shop=shop, subshop=subshop)
        training = TrainingProgram.objects.create(name='Safety Training', category='Safety', is_active=True)
        EmployeeTraining.objects.create(employee=employee, training=training, upload_batch=batch, status='Completed', completion_percentage=100.0)
        
        # 3. Generate PDF Report immediately
        resp = self.client.get(reverse('report_generate') + '?format=pdf')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Report.objects.count(), 1)
        pdf_report = Report.objects.first()
        self.assertEqual(pdf_report.export_format, 'PDF')
        self.assertTrue(pdf_report.file_path.name.endswith('.pdf'))
        self.assertTrue(pdf_report.file_path.size > 0)
        
        # 4. Generate Excel Report immediately
        resp = self.client.get(reverse('report_generate') + '?format=xlsx')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Report.objects.count(), 2)
        excel_report = Report.objects.order_by('-generated_at').first()
        self.assertEqual(excel_report.export_format, 'Excel')
        self.assertTrue(excel_report.file_path.name.endswith('.xlsx'))
        self.assertTrue(excel_report.file_path.size > 0)
        
        # 5. Generate CSV Report immediately
        resp = self.client.get(reverse('report_generate') + '?format=csv')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Report.objects.count(), 3)
        csv_report = Report.objects.order_by('-generated_at').first()
        self.assertEqual(csv_report.export_format, 'CSV')
        self.assertTrue(csv_report.file_path.name.endswith('.csv'))
        self.assertTrue(csv_report.file_path.size > 0)
        
        # 6. Delete Upload Batch -> verify reports update automatically
        old_pdf_size = pdf_report.file_path.size
        batch.delete()
        
        pdf_report.refresh_from_db()
        self.assertTrue(pdf_report.file_path.size > 0)
        self.assertNotEqual(pdf_report.file_path.size, old_pdf_size)

