import re

# Fix Admin Dashboard (home.html)
f1 = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\templates\home.html'
c1 = open(f1, 'r', encoding='utf-8').read()
# Change row-cols-xl-4 to row-cols-xl-5 for perfect 10 KPI grid
c1 = c1.replace('row-cols-xl-4', 'row-cols-xl-5')
open(f1, 'w', encoding='utf-8').write(c1)
print("Fixed home.html grid")

# Fix Shop Head Dashboard (shophead_dashboard.html)
f2 = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\templates\shophead_dashboard.html'
c2 = open(f2, 'r', encoding='utf-8').read()
# Change row-cols-xl-4 to row-cols-xl-3 for perfect 6 KPI grid
c2 = c2.replace('row-cols-xl-4', 'row-cols-xl-3')

# Combine the two rows so Pie Chart and Quick Access sit side by side
# Right now they are:
#     <div class="row g-4 mb-4">
#         <!-- Pie Chart -->
#         <div class="col-lg-6 mx-auto"> ... </div>
#     </div>
#     <div class="row g-4 mb-4">
#         <!-- Quick Access -->
#         <div class="col-md-6 mx-auto"> ... </div>
#     </div>

# Let's just find the end of the first row and start of second row and remove them
pattern = r'(<!-- Pie Chart -->.*?</div>\s*</div>\s*</div>\s*)\</div>\s*<div class="row g-4 mb-4">\s*(<!-- Quick Access -->)'
match = re.search(pattern, c2, flags=re.DOTALL)
if match:
    # Remove the </div> <div class="row"> between them
    replacement = r'\1\2'
    c2 = re.sub(pattern, replacement, c2, flags=re.DOTALL)

# Now they are in the same row. Let's change col-lg-6 mx-auto to col-lg-5 and col-md-6 mx-auto to col-lg-7
c2 = c2.replace('<div class="col-lg-6 mx-auto">', '<div class="col-lg-5">')
c2 = c2.replace('<div class="col-md-6 mx-auto">', '<div class="col-lg-7">')

open(f2, 'w', encoding='utf-8').write(c2)
print("Fixed shophead_dashboard.html grid and combined rows")
