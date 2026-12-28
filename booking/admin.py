from django.contrib import admin
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from . import services
from .models import Booking, Deposit, Job, Machine, Maintenance, Profile


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields]

    def has_manage_permission(self, request):
        return request.user.has_perm(f"booking.change_{self.model._meta.model_name}")


@admin.register(Profile)
class ProfileAdmin(ReadOnlyAdmin):
    list_display = ["__str__", "user", "created_at", "approved_at"]
    list_filter = [("approved_at", admin.EmptyFieldListFilter)]
    search_fields = ["user__username", "user__first_name"]
    list_select_related = ["user"]
    actions = ["approve"]

    @admin.action(description="Approve selected users", permissions=["manage"])
    def approve(self, request, queryset):
        for profile in queryset.select_related("user"):
            services.approve(profile)
        self.message_user(request, "Approved. Welcome emails are queued.")


@admin.register(Machine)
class MachineAdmin(admin.ModelAdmin):
    list_display = ["name", "category", "location", "opens", "closes", "slot_minutes", "weekly_limit", "is_active", "qr_code"]
    list_editable = ["is_active"]
    search_fields = ["name", "location", "category"]
    list_filter = ["category"]

    @admin.display(description="Check-in QR")
    def qr_code(self, machine):
        return format_html('<a href="{}">Open</a>', reverse("kiosk", args=[machine.pk]))


@admin.register(Booking)
class BookingAdmin(ReadOnlyAdmin):
    list_display = ["machine", "user", "start", "checked_in_at", "cancelled_at", "no_show"]
    list_filter = ["machine", "start", "no_show"]
    search_fields = ["user__username", "machine__name"]
    list_select_related = ["machine", "user"]
    actions = ["cancel"]

    @admin.action(description="Cancel selected bookings", permissions=["manage"])
    def cancel(self, request, queryset):
        for booking in queryset.filter(cancelled_at=None).select_related("machine", "user"):
            services.cancel_by_staff(booking)
        self.message_user(request, "Cancelled. Affected users will be emailed.")


@admin.register(Maintenance)
class MaintenanceAdmin(admin.ModelAdmin):
    list_display = ["machine", "start", "end", "reason"]
    list_filter = ["machine"]


@admin.register(Deposit)
class DepositAdmin(ReadOnlyAdmin):
    list_display = ["user", "amount", "paid_at", "refunded_at", "payment_id"]
    actions = ["mark_refunded"]

    @admin.action(description="Mark refunded (refund in Razorpay first)", permissions=["manage"])
    def mark_refunded(self, request, queryset):
        queryset.filter(paid_at__isnull=False, refunded_at=None).update(refunded_at=timezone.now())


@admin.register(Job)
class JobAdmin(ReadOnlyAdmin):
    list_display = ["kind", "status", "attempts", "created_at", "last_error"]
    list_filter = ["kind", ("done_at", admin.EmptyFieldListFilter)]
    actions = ["retry"]

    @admin.action(description="Retry selected jobs", permissions=["manage"])
    def retry(self, request, queryset):
        queryset.filter(done_at=None).update(attempts=0, run_after=timezone.now())
