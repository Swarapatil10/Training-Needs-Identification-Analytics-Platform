import re

f = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\templates\shophead_dashboard.html'
c = open(f, 'r', encoding='utf-8').read()

# 1. Remove "Attendance Today" KPI
# Pattern looks for the col div containing "Attendance Today"
pattern_attendance = r'\s*<div class="col">\s*<div class="dashboard-card shadow-sm border-0 p-4 h-100">\s*<div class="d-flex align-items-start justify-content-between">\s*<div>\s*<span class="text-muted">Attendance Today</span>.*?</div>\s*</div>\s*</div>\s*</div>'
c = re.sub(pattern_attendance, '', c, flags=re.DOTALL)

# 2. Remove "Pending Approvals" KPI
pattern_pending = r'\s*<div class="col">\s*<div class="dashboard-card shadow-sm border-0 p-4 h-100">\s*<div class="d-flex align-items-start justify-content-between">\s*<div>\s*<span class="text-muted">Pending Approvals</span>.*?</div>\s*</div>\s*</div>\s*</div>'
c = re.sub(pattern_pending, '', c, flags=re.DOTALL)

# 3. Change row-cols-xl-3 to row-cols-xl-4 (since there are exactly 4 KPIs left)
c = c.replace('row-cols-xl-3', 'row-cols-xl-4')

open(f, 'w', encoding='utf-8').write(c)
print('Updated KPIs and grid layout in shophead_dashboard.html')
