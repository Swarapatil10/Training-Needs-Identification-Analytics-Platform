from django.core.mail import send_mail
from django.conf import settings
from .models import Message
from django.contrib.auth import get_user_model

User = get_user_model()

def send_platform_message(sender, recipient, subject, body, trigger_email=True):
    """
    Creates an internal Message in the Communication Center and optionally sends a real email.
    """
    # Create internal message
    msg = Message.objects.create(
        sender=sender,
        recipient=recipient,
        subject=subject,
        body=body,
        is_system_notification=True
    )
    
    # Send actual email
    if trigger_email and recipient.email:
        try:
            send_mail(
                subject=subject,
                message=body,
                from_email=settings.DEFAULT_FROM_EMAIL if hasattr(settings, 'DEFAULT_FROM_EMAIL') else 'noreply@tatamotors.com',
                recipient_list=[recipient.email],
                fail_silently=True,
            )
        except Exception as e:
            print(f"Failed to send email to {recipient.email}: {str(e)}")
            
    return msg
