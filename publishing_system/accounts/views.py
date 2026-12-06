from django.http import (
    FileResponse,
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
)
from django.shortcuts import redirect, render
from django.urls import reverse
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.utils.http import urlsafe_base64_decode
from django.utils.encoding import force_str
from django.contrib.auth.tokens import default_token_generator
from .forms import UserRegistrationForm, UserUpdateForm, ProfileUpdateForm

User = get_user_model()


def register(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        form = UserRegistrationForm(request.POST)
        if form.is_valid():
            form.save()
            return redirect("login")
    else:
        form = UserRegistrationForm()
    return render(request, "registration/register.html", {"form": form})


@login_required
def home(request: HttpRequest) -> HttpResponse:
    return render(request, "home.html")


def activate(request: HttpRequest, uidb64: str, token: str) -> HttpResponse:
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    if user is not None and default_token_generator.check_token(user, token):
        user.is_active = True
        user.save()
        messages.success(request, "Your account has been activated! Now, you can login")
        return redirect("login")
    else:
        messages.error(request, "Invalid or expired activation link.")
        return redirect("register")


@login_required
def profile(request: HttpRequest) -> HttpResponse:
    assert request.user.is_authenticated
    profile = request.user.profile
    if request.method == "POST":
        u_form = UserUpdateForm(request.POST, instance=request.user)
        p_form = ProfileUpdateForm(
            request.POST,
            request.FILES,
            instance=profile,
            initial={"password": ""},
        )

        if u_form.is_valid() and p_form.is_valid():
            u_form.save()
            p_form.save()
            messages.success(request, "Profile has been updated!")
            return redirect("profile")
    else:
        u_form = UserUpdateForm(instance=request.user)
        p_form = ProfileUpdateForm(instance=profile)

    return render(
        request,
        "accounts/profile.html",
        {
            "u_form": u_form,
            "p_form": p_form,
            "avatar_url": (
                reverse("profile_avatar")
                if profile.avatar.name
                and profile.avatar.storage.exists(profile.avatar.name)
                else None
            ),
        },
    )


@login_required
def profile_avatar(request: HttpRequest) -> HttpResponseBase:
    assert request.user.is_authenticated
    avatar = request.user.profile.avatar
    if not avatar.name or not avatar.storage.exists(avatar.name):
        raise Http404("No profile photo is available.")
    return FileResponse(
        avatar.open("rb"),
        as_attachment=False,
        filename=avatar.name,
    )
