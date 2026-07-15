from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Q
from django.contrib.auth import get_user_model
from .models import Message, MessageAttachment
from .forms import ComposeMessageForm
import os

User = get_user_model()

def get_role_context(user):
    role = 'User'
    if hasattr(user, 'profile'):
        role = user.profile.role
    if user.is_superuser:
        role = 'Admin'
    return role

@login_required(login_url='login')
def inbox_view(request):
    role = get_role_context(request.user)
    query = request.GET.get('q', '')
    
    messages_list = Message.objects.filter(recipient=request.user)
    
    if query:
        messages_list = messages_list.filter(
            Q(subject__icontains=query) | 
            Q(sender__username__icontains=query) |
            Q(sender__first_name__icontains=query)
        )
        
    unread_count = Message.objects.filter(recipient=request.user, is_read=False).count()
        
    return render(request, 'communications/inbox.html', {
        'messages': messages_list,
        'role': role,
        'query': query,
        'unread_count': unread_count,
        'active_tab': 'inbox'
    })

@login_required(login_url='login')
def sent_view(request):
    role = get_role_context(request.user)
    query = request.GET.get('q', '')
    
    messages_list = Message.objects.filter(sender=request.user)
    
    if query:
        messages_list = messages_list.filter(
            Q(subject__icontains=query) | 
            Q(recipient__username__icontains=query) |
            Q(recipient__first_name__icontains=query)
        )
        
    unread_count = Message.objects.filter(recipient=request.user, is_read=False).count()
        
    return render(request, 'communications/sent.html', {
        'messages': messages_list,
        'role': role,
        'query': query,
        'unread_count': unread_count,
        'active_tab': 'sent'
    })

@login_required(login_url='login')
def compose_view(request):
    role = get_role_context(request.user)
    unread_count = Message.objects.filter(recipient=request.user, is_read=False).count()
    
    if request.method == 'POST':
        form = ComposeMessageForm(request.POST, request.FILES, user=request.user)
        if form.is_valid():
            recipient_type = form.cleaned_data.get('recipient_type')
            subject = form.cleaned_data['subject']
            body = form.cleaned_data['body']
            files = request.FILES.getlist('attachments')
            
            recipients = []
            if recipient_type == 'all_shop_heads' and role in ['Admin', 'HR Admin']:
                recipients = list(User.objects.filter(profile__role='Shop Head', is_active=True))
            else:
                recipients = [form.cleaned_data['recipient']]
                
            for recipient in recipients:
                msg = Message.objects.create(
                    sender=request.user,
                    recipient=recipient,
                    subject=subject,
                    body=body
                )
                for f in files:
                    MessageAttachment.objects.create(message=msg, file=f)
                    
            messages.success(request, 'Message sent successfully.')
            return redirect('communications:inbox')
    else:
        # Pre-fill for replies if provided
        initial = {}
        reply_to_id = request.GET.get('reply_to')
        if reply_to_id:
            try:
                original = Message.objects.get(id=reply_to_id, recipient=request.user)
                initial['subject'] = f"Re: {original.subject}"
                initial['recipient'] = original.sender
                initial['body'] = f"\n\n--- Original Message from {original.sender.username} ---\n{original.body}"
            except Message.DoesNotExist:
                pass
                
        form = ComposeMessageForm(user=request.user, initial=initial)
        
    return render(request, 'communications/compose.html', {
        'form': form,
        'role': role,
        'unread_count': unread_count,
        'active_tab': 'compose'
    })

@login_required(login_url='login')
def message_detail_view(request, pk):
    role = get_role_context(request.user)
    
    # User can view if they are sender or recipient
    try:
        msg = Message.objects.get(Q(recipient=request.user) | Q(sender=request.user), pk=pk)
    except Message.DoesNotExist:
        messages.error(request, 'Message not found.')
        return redirect('communications:inbox')
        
    # Mark as read if recipient
    if msg.recipient == request.user and not msg.is_read:
        msg.is_read = True
        msg.save(update_fields=['is_read'])
        
    unread_count = Message.objects.filter(recipient=request.user, is_read=False).count()
        
    return render(request, 'communications/message_detail.html', {
        'message': msg,
        'role': role,
        'unread_count': unread_count,
        'active_tab': 'inbox' if msg.recipient == request.user else 'sent'
    })
