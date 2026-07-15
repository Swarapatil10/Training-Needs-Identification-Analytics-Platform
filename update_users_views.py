import sys

f = r'c:\Users\ASUS\Downloads\TNI-final-main\TNI-final-main\users\views.py'
c = open(f, 'r', encoding='utf-8').read()

if 'from communications.services import send_platform_message' not in c:
    c = c.replace('from django.shortcuts import', 'from communications.services import send_platform_message\nfrom django.shortcuts import')

# Hook into user_create (after user is created)
target_str_1 = "messages.success(request, 'User created successfully!')"
if target_str_1 in c:
    replacement_1 = """messages.success(request, 'User created successfully!')
            
            # Send Welcome Message to Communication Center
            send_platform_message(
                sender=request.user,
                recipient=user,
                subject="Welcome to Tata Motors TNI Platform",
                body=f"Hello {user.username},\\n\\nYour account has been created. Your role is {role}.\\n\\nRegards,\\nHR Admin"
            )"""
    c = c.replace(target_str_1, replacement_1)

# Hook into forgot_password
target_str_2 = 'messages.success(request, f"Password reset instructions sent to {email}")'
if target_str_2 in c:
    replacement_2 = """messages.success(request, f"Password reset instructions sent to {email}")
                
                # Send Platform Message
                admin_user = User.objects.filter(is_superuser=True).first()
                if admin_user:
                    send_platform_message(
                        sender=admin_user,
                        recipient=user,
                        subject="Password Reset Request",
                        body="We received a request to reset your password. If this was not you, please contact HR Admin immediately."
                    )"""
    c = c.replace(target_str_2, replacement_2)

open(f, 'w', encoding='utf-8').write(c)
print('Updated users/views.py')
