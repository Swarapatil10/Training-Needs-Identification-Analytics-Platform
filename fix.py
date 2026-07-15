import os

f = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\dashboard\shophead_views.py'
with open(f, 'r', encoding='utf-8') as file:
    content = file.read()

target = '@shop_head_required\ndef shophead_employee_create(request):'

new_view = '''
@shop_head_required
def shophead_employee_detail(request, pk):
    employee = get_object_or_404(Employee, pk=pk)
    allowed_shops = get_user_shops(request.user)
    if employee.shop not in allowed_shops:
        raise PermissionDenied("You do not have permission to view this employee.")
    
    trainings = EmployeeTraining.objects.filter(employee=employee).select_related('training', 'upload_batch')
    attendance = Attendance.objects.filter(employee=employee).select_related('training', 'upload_batch')
    
    context = {
        'page_title': employee.name,
        'page_subtitle': f"Employee ID: {employee.employee_id or '-'}",
        'employee': employee,
        'trainings': trainings,
        'attendance': attendance,
    }
    return render(request, 'employee_detail.html', context)

'''

if 'def shophead_employee_detail' not in content:
    content = content.replace(target, new_view + target)
    with open(f, 'w', encoding='utf-8') as file:
        file.write(content)
    print("Fixed!")
else:
    print("Already exists!")
