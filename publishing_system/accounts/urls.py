from django.urls import path
from accounts import views

urlpatterns = [
    path("register/", views.register, name="legacy_register"),
    path("profile/", views.profile, name="profile"),
    path("profile/photo/", views.profile_avatar, name="profile_avatar"),
    path("activate/<uidb64>/<token>/", views.activate, name="activate"),
]
