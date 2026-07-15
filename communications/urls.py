from django.urls import path
from . import views

app_name = 'communications'

urlpatterns = [
    path('inbox/', views.inbox_view, name='inbox'),
    path('sent/', views.sent_view, name='sent'),
    path('compose/', views.compose_view, name='compose'),
    path('message/<int:pk>/', views.message_detail_view, name='message_detail'),
]
