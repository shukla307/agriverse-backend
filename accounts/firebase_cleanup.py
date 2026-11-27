"""
Removing a deleted person's things from Firebase (Phase 6 slice 2, decision §24): their Firebase login and their
Storage folders profiles/{uid}/ and listings/{uid}/.

Uses its OWN narrow key (FIREBASE_ADMIN_CREDENTIALS_PATH: Firebase Authentication Admin + object admin on our bucket
only), separate from the push key and from login (accounts/firebase.py needs no key). Empty path = cleanup off
(tests, a laptop without the key): the PendingFirebaseCleanup row simply waits.

Safety: if the same uid already belongs to a NEW account (the person signed up again before the cleanup ran),
nothing is deleted: the login and files are theirs again.
"""

import logging
from pathlib import Path

import firebase_admin
from django.conf import settings
from firebase_admin import auth, credentials, storage

from .models import PendingFirebaseCleanup, User

log = logging.getLogger(__name__)
_app = None
FOLDERS = ("profiles/{uid}/", "listings/{uid}/")


def _get_app():
    global _app
    if _app is None:
        raw = settings.FIREBASE_ADMIN_CREDENTIALS_PATH
        path = Path(raw).expanduser() if raw else None
        if path is None or not path.is_file():
            return None
        try:
            _app = firebase_admin.get_app("agriverse-admin")
        except ValueError:
            _app = firebase_admin.initialize_app(
                credential=credentials.Certificate(str(path)),
                options={"projectId": settings.FIREBASE_PROJECT_ID, "storageBucket": settings.FIREBASE_STORAGE_BUCKET,
                         "httpTimeout": 10},
                name="agriverse-admin",
            )
    return _app


def _delete_everything(app, uid: str) -> None:
    try:
        auth.delete_user(uid, app=app)
    except auth.UserNotFoundError:
        pass  # already gone: fine
    bucket = storage.bucket(app=app)
    for folder in FOLDERS:
        for blob in bucket.list_blobs(prefix=folder.format(uid=uid)):
            blob.delete()


def run(uid: str) -> bool:
    """Try once. True = done (or nothing to do). Never raises: the account is already deleted on our side."""
    row = PendingFirebaseCleanup.objects.filter(uid=uid).first()
    if row is None:
        return True
    if User.objects.filter(firebase_uid=uid).exists():
        row.delete()  # signed up again with the same Firebase login: leave it alone
        return True
    app = _get_app()
    if app is None:
        return False  # no key on this machine: wait
    try:
        _delete_everything(app, uid)
    except Exception as exc:  # noqa: BLE001 — anything from Google: log, keep the row, retry later
        row.attempts += 1
        row.last_error = f"{type(exc).__name__}: {exc}"[:300]
        row.save(update_fields=["attempts", "last_error"])
        log.warning("Firebase cleanup failed (attempt %s): %s", row.attempts, row.last_error)
        return False
    row.delete()
    return True


def retry_all() -> int:
    """run_booking_jobs: try every waiting cleanup again. Returns how many finished."""
    return sum(run(uid) for uid in PendingFirebaseCleanup.objects.values_list("uid", flat=True))
