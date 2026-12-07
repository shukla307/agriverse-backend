from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone

from .phone import INDIAN_MOBILE

phone_validator = RegexValidator(INDIAN_MOBILE, "Phone must look like +91XXXXXXXXXX (starting 6-9).")


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, phone, firebase_uid=None, **extra):
        if not phone:
            raise ValueError("phone is required")
        user = self.model(phone=phone, firebase_uid=firebase_uid, **extra)
        user.set_unusable_password()  # farmers log in with OTP only
        user.full_clean(exclude=["password"])
        user.save(using=self._db)
        return user

    def create_superuser(self, phone, password=None, **extra):
        """Admin staff only. Run: python manage.py createsuperuser"""
        if not password:
            raise ValueError("Admin users need a strong password.")
        user = self.model(phone=phone, is_staff=True, is_superuser=True, **extra)
        user.set_password(password)
        user.full_clean(exclude=["password"])
        user.save(using=self._db)
        return user


class User(AbstractBaseUser, PermissionsMixin):
    """
    A farmer (owner, renter or both). The phone number is the login.
    No username, and no usable password for normal users. See docs/05-data-model.md §3.1.
    """

    # null=True so a deleted account can give up its phone number (unique allows many NULLs).
    phone = models.CharField(max_length=13, unique=True, null=True, blank=True, validators=[phone_validator])
    firebase_uid = models.CharField(max_length=128, unique=True, null=True, blank=True)
    name = models.CharField(max_length=80, blank=True)
    photo_url = models.URLField(max_length=500, blank=True)

    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)
    deleted_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    # Default place for listings and bookings. Set by the first saved address (S6).
    home_address = models.ForeignKey(
        "accounts.Address", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    objects = UserManager()

    USERNAME_FIELD = "phone"
    REQUIRED_FIELDS: list[str] = []

    class Meta:
        verbose_name = "user"

    def __str__(self):
        return f"{self.name or '(no name)'} {self.phone or '(deleted)'}"


class Address(models.Model):
    """
    A saved place: घर / खेत / अन्य (docs/05-data-model.md §3.2).
    The pin (lat/lng) is what matters; names come from the phone's map lookup and may be blank.
    """

    class Label(models.TextChoices):
        HOME = "home", "घर"
        FIELD = "field", "खेत"
        OTHER = "other", "अन्य"

    # India's rough bounding box (docs/06-api.md §3).
    LAT_MIN, LAT_MAX = 6, 37
    LNG_MIN, LNG_MAX = 68, 98
    MAX_PER_USER = 20

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="addresses")
    label = models.CharField(max_length=10, choices=Label.choices)
    label_other = models.CharField(max_length=60, blank=True)
    lat = models.DecimalField(max_digits=9, decimal_places=6)
    lng = models.DecimalField(max_digits=9, decimal_places=6)
    village = models.CharField(max_length=120, blank=True)
    district = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=80, blank=True)
    # Private: shown to the other side only after a booking is accepted.
    landmark = models.CharField(max_length=200, blank=True)
    is_deleted = models.BooleanField(default=False)  # soft delete: old bookings keep their snapshot
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)
        indexes = [models.Index(fields=["user", "is_deleted"])]
        constraints = [
            models.CheckConstraint(
                check=~models.Q(label="other") | ~models.Q(label_other=""),
                name="address_other_needs_name",
            ),
        ]

    def __str__(self):
        return f"{self.get_label_display()} {self.village or ''} ({self.lat}, {self.lng})"


class PendingFirebaseCleanup(models.Model):
    """
    A deleted account whose Firebase login / Storage files still have to go (accounts/deletion.py).
    Removed once firebase_cleanup.run() succeeds; run_booking_jobs retries the rest every few minutes.
    Only the Firebase uid is kept: no name, no phone.
    """

    uid = models.CharField(max_length=128, unique=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.uid} ({self.attempts} tries)"


class DeletionRequest(models.Model):
    """
    "Delete my account" from the web page (khetisadhan.com/delete-account, Phase 6 slice 3, Google Play): for people
    who no longer have the app. Staff call the number to make sure it's really them, then press the admin action,
    which runs the same deletion as the app (accounts/deletion.py). The page never says whether a number is registered.
    Handled requests are forgotten after KEEP_DAYS (run_booking_jobs), as the privacy policy says.
    """

    KEEP_DAYS = 180

    class Status(models.TextChoices):
        OPEN = "open", "Open: call the number first"
        DONE = "done", "Account deleted"
        NO_ACCOUNT = "no_account", "No account with this number"
        REJECTED = "rejected", "Not deleted (not confirmed by phone)"

    phone = models.CharField(max_length=13, validators=[phone_validator])
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    # A keyed hash of the sender's IP, only to stop floods (5 an hour); never the IP itself.
    ip_hash = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    handled_at = models.DateTimeField(null=True, blank=True)
    handled_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["phone", "created_at"]), models.Index(fields=["ip_hash", "created_at"])]

    def __str__(self):
        return f"{self.phone} ({self.get_status_display()})"
