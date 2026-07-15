from django.contrib import admin
from .models import Message, MessageAttachment

class MessageAttachmentInline(admin.TabularInline):
    model = MessageAttachment
    extra = 0

@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ('subject', 'sender', 'recipient', 'sent_at', 'is_read', 'is_system_notification')
    list_filter = ('is_read', 'is_system_notification', 'sent_at')
    search_fields = ('subject', 'sender__username', 'recipient__username', 'body')
    inlines = [MessageAttachmentInline]
