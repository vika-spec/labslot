from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("signup/", views.signup, name="signup"),
    path("machines/<int:pk>/", views.machine_day, name="machine_day"),
    path("machines/<int:pk>/book/", views.book, name="book"),
    path("machines/<int:pk>/wait/", views.wait, name="wait"),
    path("bookings/", views.my_bookings, name="my_bookings"),
    path("bookings/<int:pk>/cancel/", views.cancel, name="cancel"),
    path("waitlist/<int:pk>/leave/", views.leave_waitlist, name="leave_waitlist"),
    path("profile/", views.profile, name="profile"),
    path("staff/approvals/", views.approvals, name="approvals"),
    path("checkin/<str:token>/", views.checkin, name="checkin"),
    path("deposit/", views.deposit, name="deposit"),
    path("deposit/callback/", views.deposit_callback, name="deposit_callback"),
    path("webhooks/razorpay/", views.razorpay_webhook, name="razorpay_webhook"),
    path("staff/machines/<int:pk>/qr/", views.qr, name="qr"),
    path("staff/machines/<int:pk>/checkin/", views.kiosk, name="kiosk"),
    path("staff/report/", views.report, name="report"),
]
