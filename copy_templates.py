import os

f1 = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\templates\upload_history.html'
c1 = open(f1, 'r', encoding='utf-8').read()

# Modify form action to be empty so it submits to the current URL
c1 = c1.replace('action="{% url \'upload_file\' %}"', 'action=""')

# Just to be safe, if there's any other hardcoded urls, let's leave them if they use dynamic names or we can replace them
f2 = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\templates\user_tni_upload.html'
f3 = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\templates\shophead_attendance_upload.html'

open(f2, 'w', encoding='utf-8').write(c1)
open(f3, 'w', encoding='utf-8').write(c1)
print('Done copying templates')
