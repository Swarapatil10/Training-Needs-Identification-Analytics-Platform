# Run this via: python manage.py shell -c "exec(open('scripts/dedupe_employees.py').read())"
from django.db import transaction
from dashboard.models import Employee
from django.db.models import Count

print('Starting duplicate t_number finder')

dupes = Employee.objects.values('t_number').annotate(cnt=Count('id')).filter(t_number__isnull=False).filter(t_number__gt='').filter(cnt__gt=1)
print(f'Found {dupes.count()} duplicate t_number groups')

for d in dupes:
    tnum = d['t_number']
    qs = Employee.objects.filter(t_number=tnum).order_by('created_at', 'id')
    keep = qs.first()
    others = list(qs.exclude(id=keep.id))
    print(f'Processing t_number={tnum}: keep id={keep.id}, remove {len(others)}')
    with transaction.atomic():
        for other in others:
            # reassign related FK objects to keep
            # EmployeeTraining
            from dashboard.models import EmployeeTraining, Attendance, TrainingAssignment, UploadedFile
            EmployeeTraining.objects.filter(employee=other).update(employee=keep)
            Attendance.objects.filter(employee=other).update(employee=keep)
            TrainingAssignment.objects.filter(assigned_employee=other).update(assigned_employee=keep)
            # other relations: profile user, etc.
            if other.profile_user and not keep.profile_user:
                keep.profile_user = other.profile_user
                keep.save()
            # Finally delete
            other.delete()
            print(f'Deleted duplicate employee id={other.id}')

print('Deduplication complete')
