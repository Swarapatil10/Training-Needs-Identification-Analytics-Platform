import sys

f = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\dashboard\views.py'
c = open(f, 'r', encoding='utf-8').read()

if 'from communications.services import send_platform_message' not in c:
    c = c.replace('from django.shortcuts import', 'from communications.services import send_platform_message\nfrom django.shortcuts import')

# Hook into training_assign
target_str_1 = "messages.success(request, 'Training successfully assigned to selected employees.')"
if target_str_1 in c:
    replacement_1 = """messages.success(request, 'Training successfully assigned to selected employees.')
            
            # Send Notification via Communication Center
            for emp in selected_employees:
                if emp.user:
                    send_platform_message(
                        sender=request.user,
                        recipient=emp.user,
                        subject=f"New Training Assigned: {training.name}",
                        body=f"Hello {emp.name},\\n\\nYou have been assigned a new training: {training.name}.\\nPlease review and complete the training.\\n\\nRegards,\\nHR Admin"
                    )"""
    c = c.replace(target_str_1, replacement_1)

# Hook into attendance_upload_process or similar
target_str_2 = "messages.success(request, 'Attendance records uploaded successfully')"
if target_str_2 in c:
    replacement_2 = """messages.success(request, 'Attendance records uploaded successfully')
            
            # Send Message
            send_platform_message(
                sender=request.user,
                recipient=request.user,
                subject="Attendance Upload Successful",
                body="Your recent attendance upload was processed successfully."
            )"""
    c = c.replace(target_str_2, replacement_2)

open(f, 'w', encoding='utf-8').write(c)
print('Updated dashboard/views.py')
