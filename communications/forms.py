from django import forms
from django.contrib.auth import get_user_model
from .models import Message, MessageAttachment
from dashboard.models import Shop

User = get_user_model()

class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True

class ComposeMessageForm(forms.ModelForm):
    recipient_type = forms.ChoiceField(
        choices=[
            ('single', 'Single User'),
            ('all_shop_heads', 'All Shop Heads'),
        ],
        required=False,
        widget=forms.Select(attrs={'class': 'form-select mb-3', 'id': 'recipientType'})
    )
    
    recipient = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=False,
        widget=forms.Select(attrs={'class': 'form-select', 'id': 'singleRecipient'})
    )

    attachments = forms.FileField(
        widget=MultipleFileInput(attrs={'multiple': True, 'class': 'form-control'}),
        required=False
    )

    class Meta:
        model = Message
        fields = ['subject', 'body']
        widgets = {
            'subject': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Enter subject'}),
            'body': forms.Textarea(attrs={'class': 'form-control', 'rows': 5, 'placeholder': 'Write your message...'}),
        }

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        
        if self.user:
            role = getattr(self.user.profile, 'role', 'User') if hasattr(self.user, 'profile') else 'User'
            
            if role in ['Admin', 'HR Admin'] or self.user.is_superuser:
                # Admins can message any Shop Head
                shop_heads = User.objects.filter(profile__role='Shop Head', is_active=True)
                self.fields['recipient'].queryset = shop_heads
            else:
                # Shop Heads can ONLY message HR Admins
                admins = User.objects.filter(profile__role__in=['Admin', 'HR Admin'], is_active=True) | User.objects.filter(is_superuser=True, is_active=True)
                self.fields['recipient'].queryset = admins.distinct()
                # Hide the recipient type dropdown for Shop Heads
                self.fields['recipient_type'].widget = forms.HiddenInput()
                self.fields['recipient_type'].initial = 'single'

    def clean(self):
        cleaned_data = super().clean()
        recipient_type = cleaned_data.get('recipient_type')
        recipient = cleaned_data.get('recipient')
        
        role = getattr(self.user.profile, 'role', 'User') if hasattr(self.user, 'profile') else 'User'

        if role in ['Admin', 'HR Admin'] or self.user.is_superuser:
            if recipient_type == 'single' and not recipient:
                self.add_error('recipient', 'Please select a recipient.')
        else:
            if not recipient:
                self.add_error('recipient', 'Please select an HR Admin.')
                
        return cleaned_data
