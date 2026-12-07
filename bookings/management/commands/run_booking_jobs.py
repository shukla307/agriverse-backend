"""
python manage.py run_booking_jobs   (Render Cron Job every 5 minutes, once v1 runs there; 🔑 roadmap)

  1. requests the owner didn't answer in time → expired (the same function every read and write uses lazily)
  2. accepted work that ended 12+ hours ago → completed
  3. deleted accounts whose Firebase login / Storage files are still there → tried again (Phase 6 slice 2)
  4. web deletion requests handled 180+ days ago → erased (the privacy policy's promise, slice 3)

Safe to run as often as you like and at the same time as the app: rows in use are skipped and picked up
next time. Both leave notifications for the people concerned (slice 6); pushes come in slice 7.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts import firebase_cleanup
from accounts.models import DeletionRequest
from bookings.actions import complete_done, expire_overdue
from bookings.models import Booking


class Command(BaseCommand):
    help = "Expire unanswered booking requests and complete finished work."

    def handle(self, *args, **options):
        now = timezone.now()
        expired = expire_overdue(Booking.objects.all(), now)
        completed = complete_done(now)
        cleaned = firebase_cleanup.retry_all()  # deleted accounts whose Firebase login / files are still there
        # The privacy policy promises: a handled web deletion request is erased after 180 days (slice 3).
        forgotten, _ = DeletionRequest.objects.filter(
            handled_at__lt=now - timedelta(days=DeletionRequest.KEEP_DAYS)
        ).exclude(status=DeletionRequest.Status.OPEN).delete()
        self.stdout.write(
            f"expired {len(expired)}, completed {len(completed)}, firebase cleanups {cleaned}, "
            f"old deletion requests {forgotten}"
        )
