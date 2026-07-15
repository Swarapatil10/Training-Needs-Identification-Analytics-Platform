from dashboard.views import _get_user_notifications


def notifications_processor(request):
    if request.user.is_authenticated:
        qs = _get_user_notifications(request.user)
        unread_notifications = qs.filter(is_read=False).order_by('-created_at')
        unread_count = unread_notifications.count()
        recent_notifications = qs.order_by('-created_at')[:5]

        return {
            'unread_notifications_list': unread_notifications,
            'unread_notifications_count': unread_count,
            'recent_notifications_list': recent_notifications,
        }
    return {}
