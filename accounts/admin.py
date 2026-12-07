from django.contrib import admin, messages
from django.utils import timezone
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from . import deletion
from .models import Address, DeletionRequest, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ("-date_joined",)
    list_display = ("phone", "name", "is_active", "is_staff", "date_joined")
    list_filter = ("is_active", "is_staff")
    search_fields = ("phone", "name")
    readonly_fields = ("firebase_uid", "date_joined", "last_seen_at", "deleted_at", "last_login")
    fieldsets = (
        (None, {"fields": ("phone", "name", "photo_url", "firebase_uid", "home_address")}),
        ("Status", {"fields": ("is_active", "deleted_at", "date_joined", "last_seen_at", "last_login")}),
        ("Admin access", {"fields": ("is_staff", "is_superuser", "password", "groups", "user_permissions")}),
    )
    add_fieldsets = ((None, {"classes": ("wide",), "fields": ("phone", "password1", "password2", "is_staff")}),)


@admin.register(Address)
class AddressAdmin(admin.ModelAdmin):
    list_display = ("user", "label", "label_other", "village", "state", "is_deleted", "created_at")
    list_filter = ("label", "is_deleted")
    search_fields = ("user__phone", "village", "label_other")
    raw_id_fields = ("user",)


@admin.register(DeletionRequest)
class DeletionRequestAdmin(admin.ModelAdmin):
    """Web deletion requests (slice 3). Call the number first; then select it and run the action."""

    list_display = ("phone", "status", "account_found", "created_at", "handled_at", "handled_by")
    list_filter = ("status",)
    search_fields = ("phone",)
    readonly_fields = ("phone", "ip_hash", "created_at", "handled_at", "handled_by")
    fields = ("phone", "status", "note", "created_at", "handled_at", "handled_by", "ip_hash")
    actions = ("delete_account_after_call", "mark_not_confirmed")

    @admin.display(boolean=True, description="Account found")
    def account_found(self, obj):
        return User.objects.filter(phone=obj.phone, deleted_at__isnull=True).exists()

    @admin.action(description="Delete the account for this number (I called and it's really them)")
    def delete_account_after_call(self, request, queryset):
        done = none = 0
        for r in queryset.filter(status=DeletionRequest.Status.OPEN):
            user = User.objects.filter(phone=r.phone, deleted_at__isnull=True).first()
            if user is None:
                r.status = DeletionRequest.Status.NO_ACCOUNT
                none += 1
            else:
                deletion.delete_account(user)  # the same routine as the app's "खाता हटाएँ"
                r.status = DeletionRequest.Status.DONE
                done += 1
            r.handled_at, r.handled_by = timezone.now(), request.user
            r.save()
        self.message_user(request, f"Deleted {done} account(s); {none} number(s) had no account.", messages.SUCCESS)

    @admin.action(description="Not deleted: the person didn't confirm on the phone")
    def mark_not_confirmed(self, request, queryset):
        n = queryset.filter(status=DeletionRequest.Status.OPEN).update(
            status=DeletionRequest.Status.REJECTED, handled_at=timezone.now(), handled_by=request.user
        )
        self.message_user(request, f"{n} request(s) closed without deleting.", messages.INFO)
