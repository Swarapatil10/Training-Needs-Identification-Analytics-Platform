import re
f = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\templates\shophead_dashboard.html'
c = open(f, 'r', encoding='utf-8').read()

# 1. Remove compliance rate
c = re.sub(r'\s*<div class="col">\s*<div class="dashboard-card shadow-sm border-0 p-4 h-100">\s*<div class="d-flex align-items-start justify-content-between">\s*<div>\s*<span class="text-muted">Compliance Rate</span>.*?</div>\s*</div>\s*</div>\s*</div>', '', c, flags=re.DOTALL)

# 2. Remove Upcoming / Recent Training Needs
c = re.sub(r'\s*<!-- Latest Upload & Upcoming Trainings -->\s*<div class="col-lg-8">\s*<div class="card shadow-sm border-0 h-100">\s*<div class="card-header bg-white py-3 d-flex justify-content-between align-items-center">\s*<h6 class="mb-0 text-dark fw-bold">Upcoming / Recent Training Needs</h6>.*?</div>\s*</div>\s*</div>', '', c, flags=re.DOTALL)

# 3. Remove Your Latest Upload Batch
c = re.sub(r'\s*<!-- Latest Upload Details -->\s*<div class="col-md-6">\s*<div class="card shadow-sm border-0">\s*<div class="card-header bg-white py-3">\s*<h6 class="mb-0 text-dark fw-bold">Your Latest Upload Batch</h6>.*?</div>\s*</div>\s*</div>', '', c, flags=re.DOTALL)

# Center remaining items
c = c.replace('<div class="col-lg-4">', '<div class="col-lg-6 mx-auto">')
c = c.replace('<!-- Quick Access -->\n        <div class="col-md-6">', '<!-- Quick Access -->\n        <div class="col-md-6 mx-auto">')

open(f, 'w', encoding='utf-8').write(c)
print('Updated shophead_dashboard.html')

f2 = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\templates\shophead_activity_log.html'
if __import__('os').path.exists(f2):
    c2 = open(f2, 'r', encoding='utf-8').read()
    c2 = re.sub(r'<h3 class="fw-bold">My Activity Log</h3>\s*<p class="text-muted mb-0">Review a history of actions performed by your user account.</p>', '', c2)
    open(f2, 'w', encoding='utf-8').write(c2)
    print('Updated shophead_activity_log.html')
else:
    print('shophead_activity_log.html not found')

f3 = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\templates\shophead_report_list.html'
c3 = open(f3, 'r', encoding='utf-8').read()
c3 = re.sub(r'<button type="submit" name="format" value="csv" class="btn btn-primary btn-sm flex-fill".*?<i class="bi bi-file-earmark-spreadsheet"></i> CSV\s*</button>', '', c3, flags=re.DOTALL)
open(f3, 'w', encoding='utf-8').write(c3)
print('Updated shophead_report_list.html')
