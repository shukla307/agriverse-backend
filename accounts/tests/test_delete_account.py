"""DELETE /api/me/ + GET /api/me/deletion-preview/ (Phase 6 slice 2, Google Play): accounts/deletion.py, 05 §8."""

from unittest import mock

import pytest
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken
from rest_framework_simplejwt.tokens import RefreshToken

from accounts import firebase_cleanup
from accounts.models import Address, PendingFirebaseCleanup, User
from bookings.models import Booking
from bookings.tests.conftest import *  # noqa: F401,F403  (frozen Mon 2026-11-23 07:30 IST, Ramesh's tractor, Suresh)
from bookings.tests.conftest import MON, TUE, book
from listings.models import Listing, Photo
from notifications.models import DeviceToken, Notification

S = Booking.Status
pytestmark = pytest.mark.django_db


def delete_me(client, body=None):
    return client.delete("/api/me/", {"confirm": True} if body is None else body, format="json")


@pytest.fixture
def fake_cleanup(monkeypatch):
    """Firebase stands in: records which uids got their login + files deleted."""
    done: list[str] = []
    monkeypatch.setattr(firebase_cleanup, "_get_app", lambda: object())
    monkeypatch.setattr(firebase_cleanup, "_delete_everything", lambda app, uid: done.append(uid))
    return done


def test_nothing_happens_without_confirm(as_renter, renter):
    for body in ({}, {"confirm": False}, {"confirm": "yes"}):
        res = delete_me(as_renter, body)
        assert res.status_code == 400
        assert res.json()["error"]["fields"] == {"confirm": "required"}
    renter.refresh_from_db()
    assert renter.is_active and renter.name == "Suresh" and renter.deleted_at is None


def test_preview_counts_what_would_be_cancelled_and_removed(as_owner, tractor, renter):
    book(tractor, tractor.opt_hour, renter, TUE, 8, 10, status=S.REQUESTED, expires_at=tractor.created_at.replace(year=2027))
    book(tractor, tractor.opt_hour, renter, TUE, 12, 14)  # accepted
    book(tractor, tractor.opt_hour, renter, MON, 7, 8, status=S.REQUESTED)  # answer time ran out at 7:00: not counted
    book(tractor, tractor.opt_hour, renter, TUE, 16, 17, status=S.COMPLETED)
    assert as_owner.get("/api/me/deletion-preview/").json() == {"bookings": 2, "listings": 1}


def test_renter_deletes_their_bookings_are_cancelled_and_the_owner_hears_without_a_name(
    as_renter, renter, owner, tractor, django_capture_on_commit_callbacks
):
    waiting = book(tractor, tractor.opt_hour, renter, TUE, 8, 10, status=S.REQUESTED,
                   expires_at=tractor.created_at.replace(year=2027))
    confirmed = book(tractor, tractor.opt_cult, renter, TUE, 12, 14)
    past = book(tractor, tractor.opt_hour, renter, TUE, 16, 17, status=S.COMPLETED)
    past.field_landmark = "नहर के पास"
    past.save()
    with django_capture_on_commit_callbacks(execute=True):
        assert delete_me(as_renter).status_code == 204

    for b in (waiting, confirmed):
        b.refresh_from_db()
        assert b.status == S.CANCELLED_BY_RENTER
        assert b.events.last().actor_id == renter.pk
    past.refresh_from_db()
    assert past.status == S.COMPLETED and past.field_landmark == ""  # history stays, the private landmark goes

    told = Notification.objects.filter(user=owner, type=Notification.Type.BOOKING_CANCELLED_BY_RENTER)
    assert told.count() == 2
    assert all(n.params["renter"] == "" for n in told)  # the app and the push say "हटाया गया यूज़र"
    assert not Notification.objects.filter(user=renter).exists()

    # What the owner's app gets for the old booking: no name, no village, no phone.
    as_renter.force_authenticate(owner)
    owner_view = as_renter.get(f"/api/bookings/{past.pk}/").json()
    assert owner_view["renter"] == {"name": "", "village": ""}
    assert owner_view["contact"]["renter_phone"] is None


def test_the_person_is_anonymous_and_everything_personal_is_gone(as_renter, renter, django_capture_on_commit_callbacks):
    renter.photo_url = "https://firebasestorage.googleapis.com/v0/b/x/o/profiles%2Fuid-renter%2Favatar.jpg"
    renter.save()
    Address.objects.create(user=renter, label="field", lat="25.4", lng="81.9", landmark="पुल के पास")
    DeviceToken.objects.create(user=renter, token="phone-1")
    with django_capture_on_commit_callbacks(execute=True):
        delete_me(as_renter)

    renter.refresh_from_db()
    assert (renter.name, renter.photo_url, renter.phone, renter.firebase_uid) == ("", "", None, None)
    assert not renter.is_active and renter.deleted_at is not None and renter.home_address_id is None
    assert not Address.objects.filter(user=renter).exists()
    assert not DeviceToken.objects.filter(user=renter).exists()


def test_owner_deletes_machines_leave_search_and_renters_hear(
    as_owner, owner, renter, tractor, django_capture_on_commit_callbacks
):
    Photo.objects.create(listing=tractor, url="https://x/full.jpg", thumb_url="https://x/t.jpg",
                         storage_path="listings/uid-owner/1/a_full.jpg")
    confirmed = book(tractor, tractor.opt_hour, renter, TUE, 8, 10)
    with django_capture_on_commit_callbacks(execute=True):
        assert delete_me(as_owner).status_code == 204

    tractor.refresh_from_db()
    assert tractor.status == Listing.Status.REMOVED and tractor.landmark == ""
    assert not Photo.objects.filter(listing=tractor).exists()
    confirmed.refresh_from_db()
    assert confirmed.status == S.CANCELLED_BY_OWNER
    n = Notification.objects.get(user=renter, type=Notification.Type.BOOKING_CANCELLED_BY_OWNER)
    assert n.params["owner"] == ""

    other = User.objects.create_user(phone="+919800000001", firebase_uid="uid-x", name="X")
    other.home_address = Address.objects.create(user=other, label="home", lat="25.44", lng="81.90")
    other.save()
    as_owner.force_authenticate(other)
    found = as_owner.get("/api/search/", {"lat": "25.44", "lng": "81.90", "radius": 10}).json()
    assert found["results"] == []
    assert as_owner.get(f"/api/listings/{tractor.pk}/").status_code in (404, 410)


def test_the_push_never_carries_the_name(as_renter, renter, tractor, monkeypatch):
    """The push is built from the notifications as they were made, so the name must be gone BEFORE cancelling."""
    from notifications import push  # noqa: PLC0415

    pushed = []
    monkeypatch.setattr(push, "after_commit", lambda saved: pushed.extend(dict(n.params) for n in saved))
    book(tractor, tractor.opt_hour, renter, TUE, 12, 14)
    delete_me(as_renter)
    assert [p["renter"] for p in pushed] == [""]


def test_old_notifications_of_other_people_forget_the_name(as_renter, renter, owner, tractor):
    b = book(tractor, tractor.opt_hour, renter, MON, 8, 9, status=S.COMPLETED)
    old = Notification.objects.create(user=owner, booking=b, type=Notification.Type.BOOKING_COMPLETED, role="owner",
                                      params={"renter": "Suresh", "owner": "Ramesh", "machine": "ट्रैक्टर"})
    delete_me(as_renter)
    old.refresh_from_db()
    assert old.params == {"renter": "", "owner": "Ramesh", "machine": "ट्रैक्टर"}


def test_tokens_stop_working(api, renter):
    refresh = RefreshToken.for_user(renter)
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {refresh.access_token}")
    assert api.get("/api/me/").status_code == 200
    assert delete_me(api).status_code == 204
    assert api.get("/api/me/").status_code == 401  # the access token: user inactive
    api.credentials()
    res = api.post("/api/auth/token/refresh/", {"refresh": str(refresh)}, format="json")
    assert res.status_code == 401  # the refresh token: blacklisted
    assert BlacklistedToken.objects.filter(token__jti=refresh["jti"]).exists()  # blocked for good, not only "inactive"


def test_the_same_number_can_sign_up_again_as_a_new_person(api, renter):
    api.force_authenticate(renter)
    delete_me(api)
    api.force_authenticate(None)
    with mock.patch("accounts.firebase.verify_id_token", return_value={"uid": "new-uid", "phone_number": "+919812345678"}):
        res = api.post("/api/auth/firebase/", {"firebase_id_token": "t"}, format="json")
    assert res.status_code == 200
    body = res.json()
    assert body["is_new_user"] is True and body["user"]["name"] == ""
    assert User.objects.get(phone="+919812345678").pk != renter.pk


# --- Firebase login + Storage files (the narrow key) ---------------------------------------------------


def test_firebase_login_and_files_are_deleted_after_saving(as_renter, fake_cleanup, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        delete_me(as_renter)
    assert fake_cleanup == ["uid-renter"]
    assert not PendingFirebaseCleanup.objects.exists()


def test_without_the_key_the_cleanup_waits_for_the_next_job_run(as_renter, monkeypatch,
                                                               django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        delete_me(as_renter)  # conftest: no key in tests
    assert PendingFirebaseCleanup.objects.get().uid == "uid-renter"

    done = []
    monkeypatch.setattr(firebase_cleanup, "_get_app", lambda: object())
    monkeypatch.setattr(firebase_cleanup, "_delete_everything", lambda app, uid: done.append(uid))
    from django.core.management import call_command  # noqa: PLC0415

    call_command("run_booking_jobs")
    assert done == ["uid-renter"] and not PendingFirebaseCleanup.objects.exists()


def test_a_google_error_is_logged_and_retried_never_raised(as_renter, monkeypatch, django_capture_on_commit_callbacks):
    monkeypatch.setattr(firebase_cleanup, "_get_app", lambda: object())

    def boom(app, uid):
        raise RuntimeError("503 from Google")

    monkeypatch.setattr(firebase_cleanup, "_delete_everything", boom)
    with django_capture_on_commit_callbacks(execute=True):
        assert delete_me(as_renter).status_code == 204  # the account is deleted on our side anyway
    row = PendingFirebaseCleanup.objects.get()
    assert row.attempts == 1 and "503" in row.last_error
    monkeypatch.setattr(firebase_cleanup, "_delete_everything", lambda app, uid: None)
    assert firebase_cleanup.retry_all() == 1
    assert not PendingFirebaseCleanup.objects.exists()


def test_a_uid_that_signed_up_again_is_never_deleted(as_renter, renter, fake_cleanup):
    delete_me(as_renter)  # no on_commit run here: the cleanup is still waiting
    User.objects.create_user(phone="+919812345678", firebase_uid="uid-renter")  # same Firebase login, new account
    assert firebase_cleanup.retry_all() == 1
    assert fake_cleanup == [] and not PendingFirebaseCleanup.objects.exists()


def test_deleting_twice_does_nothing_more(renter, fake_cleanup):
    from accounts.deletion import delete_account  # noqa: PLC0415

    delete_account(renter)
    delete_account(User.objects.get(pk=renter.pk))
    assert PendingFirebaseCleanup.objects.count() == 1


def test_delete_needs_login(api):
    assert delete_me(api).status_code == 401
    assert api.get("/api/me/deletion-preview/").status_code == 401
