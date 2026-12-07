"""Public pages (Phase 6 slice 3, Google Play): /privacy/, /terms/, /delete-account/ + the admin action."""

from datetime import timedelta

import pytest
from django.contrib.admin.sites import site as admin_site
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from accounts.admin import DeletionRequestAdmin
from accounts.models import Address, DeletionRequest, User
from accounts.phone import clean_indian_mobile

pytestmark = pytest.mark.django_db


@pytest.fixture
def web():
    return Client(enforce_csrf_checks=True)  # like a real browser: proves the form works without a CSRF cookie


def send(web, phone, **extra):
    return web.post("/delete-account/", {"phone": phone, **extra}, REMOTE_ADDR="10.1.2.3")


# --- the pages ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/privacy/", "/terms/", "/delete-account/"])
def test_pages_are_public_and_name_the_owner(web, path):
    res = web.get(path)
    assert res.status_code == 200
    html = res.content.decode()
    assert "Kshitiza Shukla" in html and "kshitizashukla001@gmail.com" in html and "+91 93358 78887" in html


def test_privacy_policy_says_the_important_facts_in_both_languages(web):
    html = web.get("/privacy/").content.decode()
    assert 'id="hi"' in html and 'id="en"' in html
    for fact in [
        "सिर्फ़ बुकिंग पक्की होने के बाद",          # phone/pin only after acceptance
        "Only after a booking is confirmed",
        "does not collect location in the background",
        "we receive only the text",                 # voice
        "Singapore", "Mumbai, India",               # where data lives
        "Data Protection Board of India",
        "180 days", "within 30 days",
        "/delete-account/",
    ]:
        assert fact in html, fact


def test_terms_cover_user_content_rules_reporting_and_removal(web):
    html = web.get("/terms/").content.decode()
    for fact in ["नकली मशीन", "Fake machines", "शिकायत करें", "close the account", "Pay the owner directly", "18 or older"]:
        assert fact in html, fact


# --- the deletion form ----------------------------------------------------------------------------------


@pytest.mark.parametrize("typed, clean", [
    ("98765 43210", "+919876543210"), ("+91-98765-43210", "+919876543210"), ("098765 43210", "+919876543210"),
    ("919876543210", "+919876543210"), ("5876543210", None), ("12345", None), ("", None),
])
def test_phone_cleaning_matches_the_app(typed, clean):
    assert clean_indian_mobile(typed) == clean


def test_a_request_is_saved_and_the_answer_never_says_if_the_number_is_registered(web):
    User.objects.create_user(phone="+919876543210", firebase_uid="u1", name="Ramesh")
    registered = send(web, "98765 43210")
    unknown = send(web, "91234 56789")
    assert registered.status_code == unknown.status_code == 200
    assert "अनुरोध मिल गया" in registered.content.decode()
    strip = lambda r: r.content.decode()  # noqa: E731
    assert strip(registered) == strip(unknown)  # the same page, word for word
    assert set(DeletionRequest.objects.values_list("phone", flat=True)) == {"+919876543210", "+919123456789"}
    r = DeletionRequest.objects.get(phone="+919876543210")
    assert r.status == DeletionRequest.Status.OPEN and r.ip_hash and "10.1.2.3" not in r.ip_hash


def test_a_wrong_number_shows_the_approved_message_and_saves_nothing(web):
    res = send(web, "5876543210")
    assert res.status_code == 400
    assert "सही 10 अंकों का मोबाइल नंबर डालें" in res.content.decode()
    assert not DeletionRequest.objects.exists()


def test_the_same_number_twice_makes_one_open_request(web):
    send(web, "9876543210")
    send(web, "+91 98765 43210")
    assert DeletionRequest.objects.count() == 1


def test_robots_filling_the_hidden_field_save_nothing(web):
    res = send(web, "9876543210", website="http://spam.example")
    assert res.status_code == 200 and not DeletionRequest.objects.exists()


def test_at_most_5_an_hour_from_one_sender(web):
    for i in range(5):
        assert send(web, f"98765432{i}0").status_code == 200
    res = send(web, "9876543299")
    assert res.status_code == 429
    assert DeletionRequest.objects.count() == 5
    assert web.post("/delete-account/", {"phone": "9876543299"}, REMOTE_ADDR="10.9.9.9").status_code == 200


# --- the admin action: the same deletion as the app ------------------------------------------------------


def test_admin_action_deletes_the_account_after_the_call(rf):
    staff = User.objects.create_superuser(phone="+919000000000", password="x-strong-pass-1")
    ramesh = User.objects.create_user(phone="+919876543210", firebase_uid="u1", name="Ramesh")
    ramesh.home_address = Address.objects.create(user=ramesh, label="home", lat="25.4", lng="81.9")
    ramesh.save()
    found = DeletionRequest.objects.create(phone="+919876543210")
    nobody = DeletionRequest.objects.create(phone="+919123456789")

    request = rf.post("/admin/")
    request.user = staff
    model_admin = DeletionRequestAdmin(DeletionRequest, admin_site)
    model_admin.message_user = lambda *a, **k: None
    model_admin.delete_account_after_call(request, DeletionRequest.objects.all())

    ramesh.refresh_from_db()
    assert ramesh.deleted_at is not None and ramesh.phone is None and ramesh.name == ""
    found.refresh_from_db()
    nobody.refresh_from_db()
    assert (found.status, found.handled_by_id) == (DeletionRequest.Status.DONE, staff.pk)
    assert nobody.status == DeletionRequest.Status.NO_ACCOUNT


def test_handled_requests_are_erased_after_180_days_open_ones_never():
    old = timezone.now() - timedelta(days=181)
    DeletionRequest.objects.create(phone="+919876543210", status="done", handled_at=old)
    DeletionRequest.objects.create(phone="+919876543211", status="done", handled_at=timezone.now())
    DeletionRequest.objects.create(phone="+919876543212")  # still open: kept
    call_command("run_booking_jobs")
    assert set(DeletionRequest.objects.values_list("phone", flat=True)) == {"+919876543211", "+919876543212"}
