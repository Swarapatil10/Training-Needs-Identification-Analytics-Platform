import os
# pyrefly: ignore [missing-import]
from django.db.models.signals import post_save, post_delete
# pyrefly: ignore [missing-import]
from django.dispatch import receiver

from .models import UploadBatch, Report, UploadedFile
from .services import regenerate_all_reports
from .analytics import create_analytics_snapshot


@receiver(post_save, sender=UploadBatch)
def uploadbatch_post_save(sender, instance, created, **kwargs):
    """Trigger report regeneration and create analytics snapshot when an UploadBatch is marked completed."""
    try:
        if instance.status == UploadBatch.STATUS_COMPLETED:
            # Offload heavy analytics and report generation to a background thread
            import threading

            def _background_tasks(batch_instance):
                try:
                    create_analytics_snapshot(batch_instance)
                except Exception:
                    pass
                try:
                    regenerate_all_reports()
                except Exception:
                    pass

            t = threading.Thread(target=_background_tasks, args=(instance,))
            t.daemon = True
            t.start()
    except Exception:
        # never raise from signal
        return


@receiver(post_delete, sender=UploadBatch)
def uploadbatch_post_delete(sender, instance, **kwargs):
    """Trigger report regeneration when an UploadBatch is deleted."""
    try:
        regenerate_all_reports()
    except Exception:
        # never raise from signal
        return


@receiver(post_delete, sender=UploadedFile)
def delete_file_on_uploadedfile_delete(sender, instance, **kwargs):
    """Delete the actual physical file from storage when its record is deleted."""
    try:
        if instance.file and os.path.isfile(instance.file.path):
            os.remove(instance.file.path)
    except Exception:
        pass

