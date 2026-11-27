"""
Deleting an account (Phase 6 slice 2, Google Play requirement; docs/05-data-model.md §8, decision §24).

    preview(user)        what will happen, for the app's confirm screen (how many bookings get cancelled, machines)
    delete_account(user) THE one routine: the app (DELETE /api/me/) and, in slice 3, the web deletion request use it

One transaction, in this order:
  1. lock the person and every machine involved (the same listing lock as bookings, 05 §5)
  2. anonymise FIRST: name, photo, phone and Firebase uid cleared, is_active off, deleted_at set. So every
     notification and push made below already says "हटाया गया यूज़र" (the app's word for an empty name)
  3. their waiting / confirmed bookings, on both sides, are cancelled; the other person hears (notify.py), like any
     cancel by that person, without a reason chip
  4. their machines are removed (photos' rows too), their private landmarks cleared
  5. their places, push addresses and own notifications deleted; the other people's notifications lose this name;
     every refresh token is blacklisted (their access token already stops: the user is inactive)
Past bookings stay, so the other person's history still makes sense, just without the name.

After the transaction is saved: the Firebase login and the Storage folders (profiles/{uid}/, listings/{uid}/) are
deleted with the narrow key (firebase_cleanup.py). If that fails, a PendingFirebaseCleanup row stays and
run_booking_jobs tries again.
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from bookings.actions import RULES, change, expire_overdue
from bookings.models import Booking
from listings.models import Listing, Photo
from notifications.models import DeviceToken, Notification
from notifications.notify import booking_changed

from . import firebase_cleanup
from .models import Address, PendingFirebaseCleanup, User

S = Booking.Status


def _open_bookings(user):
    """Bookings that still hold a machine and involve this person, on either side."""
    return Booking.objects.filter(Q(renter=user) | Q(listing__owner=user), status__in=Booking.ACTIVE)


def preview(user, now=None) -> dict:
    """For the confirm screen: what deleting would cancel and remove right now (stale requests don't count)."""
    now = now or timezone.now()
    live = _open_bookings(user).exclude(status=S.REQUESTED, expires_at__lte=now)
    return {
        "bookings": live.count(),
        "listings": Listing.objects.filter(owner=user).exclude(status=Listing.Status.REMOVED).count(),
    }


def delete_account(user: User, now=None) -> None:
    now = now or timezone.now()
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user.pk)
        if user.deleted_at is not None:
            return  # already deleted (a double tap, or the web request after the app)
        uid = user.firebase_uid

        # 1. The same lock as a new booking and the owner's actions, machine by machine in id order (no deadlocks).
        listing_ids = sorted(
            set(Listing.objects.filter(owner=user).values_list("pk", flat=True))
            | set(Booking.objects.filter(renter=user, status__in=Booking.ACTIVE).values_list("listing_id", flat=True))
        )
        list(Listing.objects.select_for_update(of=("self",)).filter(pk__in=listing_ids).order_by("pk"))
        expire_overdue(Booking.objects.filter(listing_id__in=listing_ids), now)

        # 2. Anonymous first, so what's said below never names them.
        user.name = ""
        user.photo_url = ""
        user.phone = None
        user.firebase_uid = None
        user.is_active = False
        user.deleted_at = now
        user.home_address = None
        user.save()

        # 3. Cancel what's still on, as that person, so the OTHER side hears (never the one deleting).
        cancelled: dict[str, list[Booking]] = {}
        for b in _open_bookings(user).select_related("listing").order_by("pk"):
            rule = RULES[("cancel", "owner" if b.listing.owner_id == user.pk else "renter")]
            change(b, rule, "cancel", user, "", "", now)
            cancelled.setdefault(rule.to, []).append(b)
        for to_status, rows in cancelled.items():
            booking_changed(rows, to_status, actor=user)  # one notification per booking (or old per-day group)

        # 4. Their machines leave search for good; private details go.
        Listing.objects.filter(owner=user).update(status=Listing.Status.REMOVED, landmark="")
        Photo.objects.filter(listing__owner=user).delete()  # the files: after commit, with the folder
        Booking.objects.filter(renter=user).update(field_landmark="")

        # 5. Everything else that is theirs.
        Address.objects.filter(user=user).delete()
        DeviceToken.objects.filter(user=user).delete()
        Notification.objects.filter(user=user).delete()
        _forget_name_in_others_notifications(user)
        BlacklistedToken.objects.bulk_create(
            [BlacklistedToken(token=t) for t in OutstandingToken.objects.filter(user=user)], ignore_conflicts=True
        )

        if uid:
            PendingFirebaseCleanup.objects.get_or_create(uid=uid)
            transaction.on_commit(lambda: firebase_cleanup.run(uid))


def _forget_name_in_others_notifications(user: User) -> None:
    """The other people's old notifications keep a snapshot of first names (notify.params): drop this person's."""
    for key, mine in (("renter", Q(booking__renter=user)), ("owner", Q(booking__listing__owner=user))):
        for n in Notification.objects.filter(mine).exclude(**{f"params__{key}": ""}):
            n.params = {**n.params, key: ""}
            n.save(update_fields=["params"])
