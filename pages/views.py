"""
Public web pages (Phase 6 slice 3, Google Play): privacy policy, terms, and "delete my account" for people who no
longer have the app. Hindi first, English below, on one page. Served by Django at /privacy/, /terms/ and
/delete-account/; khetisadhan.com shows them through Netlify (docs/09-staging-setup.md, the _redirects file).

The deletion form:
  - never says whether a number has an account (the same "received" page for every valid number)
  - is csrf_exempt: nobody is logged in, so there is no session a forged form could misuse, and Django's CSRF
    check would refuse the POST when it comes through Netlify (Origin khetisadhan.com ≠ Host api.khetisadhan.com).
    Instead: a hidden honeypot field, 5 requests an hour per sender, one open request per number
  - stores only the number, the time and a keyed hash of the IP (never the IP)
"""

import hashlib
import hmac
from datetime import timedelta

from django.conf import settings
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from accounts.models import DeletionRequest
from accounts.phone import clean_indian_mobile

PER_HOUR = 5


def site() -> dict:
    """The owner's details, the same on every page (decision §24)."""
    return {
        "owner_name": settings.SITE_OWNER_NAME,
        "contact_email": settings.SITE_CONTACT_EMAIL,
        "support_phone": settings.SITE_PHONE,
        "updated": settings.SITE_POLICY_UPDATED,
    }


def privacy(request):
    return render(request, "pages/privacy.html", site())


def terms(request):
    return render(request, "pages/terms.html", site())


def _ip_hash(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    ip = forwarded.split(",")[0].strip() or request.META.get("REMOTE_ADDR", "")
    return hmac.new(settings.SECRET_KEY.encode(), ip.encode(), hashlib.sha256).hexdigest()


@csrf_exempt
@require_http_methods(["GET", "POST"])
def delete_account(request):
    ctx = site()
    if request.method == "GET":
        return render(request, "pages/delete_account.html", ctx)

    if request.POST.get("website"):  # the hidden field: only robots fill it in
        return render(request, "pages/delete_received.html", ctx)
    phone = clean_indian_mobile(request.POST.get("phone"))
    if phone is None:
        return render(request, "pages/delete_account.html", {**ctx, "bad_phone": True,
                                                             "typed": (request.POST.get("phone") or "")[:20]},
                      status=400)
    ip = _ip_hash(request)
    now = timezone.now()
    if DeletionRequest.objects.filter(ip_hash=ip, created_at__gte=now - timedelta(hours=1)).count() >= PER_HOUR:
        return render(request, "pages/delete_account.html", {**ctx, "too_many": True}, status=429)
    if not DeletionRequest.objects.filter(phone=phone, status=DeletionRequest.Status.OPEN).exists():
        DeletionRequest.objects.create(phone=phone, ip_hash=ip)
    return render(request, "pages/delete_received.html", ctx)
