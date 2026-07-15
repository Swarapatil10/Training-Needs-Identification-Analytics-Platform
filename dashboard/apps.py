from django.apps import AppConfig


class DashboardConfig(AppConfig):
    name = 'dashboard'
    def ready(self):
        # import signals to register them
        try:
            from . import signals  # noqa: F401
        except Exception:
            pass
