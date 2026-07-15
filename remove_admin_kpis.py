import re

f = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\templates\home.html'
c = open(f, 'r', encoding='utf-8').read()

# 1. Remove "Attendance Uploaded Today" KPI
pattern1 = r'\s*<div class="col">\s*<div class="dashboard-card shadow-sm border-0 p-4 h-100">\s*<div class="d-flex align-items-start justify-content-between">\s*<div>\s*<span class="text-muted">Attendance Uploaded Today</span>.*?</div>\s*</div>\s*</div>\s*</div>'
c = re.sub(pattern1, '', c, flags=re.DOTALL)

# 2. Remove "Pending Attendance Uploads" KPI
pattern2 = r'\s*<div class="col">\s*<div class="dashboard-card shadow-sm border-0 p-4 h-100">\s*<div class="d-flex align-items-start justify-content-between">\s*<div>\s*<span class="text-muted">Pending Attendance Uploads</span>.*?</div>\s*</div>\s*</div>\s*</div>'
c = re.sub(pattern2, '', c, flags=re.DOTALL)

# 3. Remove "Active Shop Heads" KPI
pattern3 = r'\s*<div class="col">\s*<div class="dashboard-card shadow-sm border-0 p-4 h-100">\s*<div class="d-flex align-items-start justify-content-between">\s*<div>\s*<span class="text-muted">Active Shop Heads</span>.*?</div>\s*</div>\s*</div>\s*</div>'
c = re.sub(pattern3, '', c, flags=re.DOTALL)

# Change row-cols-xl-5 back to row-cols-xl-4 (since 7 KPIs: 4 on top, 3 on bottom is acceptable)
c = c.replace('row-cols-xl-5', 'row-cols-xl-4')

open(f, 'w', encoding='utf-8').write(c)
print('Updated KPIs in admin home.html')
