import re
f = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\templates\profile.html'
c = open(f, 'r', encoding='utf-8').read()

c = c.replace('Save Changes', 'Save Profile')
c = c.replace('<h5 class="fw-bold text-dark mb-0">Profile Information</h5>', '<h5 class="fw-bold text-dark mb-0"><i class="bi bi-person-vcard text-primary me-2"></i>Personal & Assignment Info</h5>')

open(f, 'w', encoding='utf-8').write(c)
print('Updated Shop Head text')
