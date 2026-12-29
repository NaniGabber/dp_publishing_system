from typing import Any, cast

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from .models import Profile

User = get_user_model()


class UserRegistrationForm(UserCreationForm):  # type: ignore[type-arg]
    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ["username", "email"]

    def clean_email(self) -> str:
        email = cast(str, self.cleaned_data["email"])
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists!")
        return email

    def save(self, commit: bool = True) -> Any:
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        if commit:
            user.save()
        return user


class UserUpdateForm(forms.ModelForm):  # type: ignore[type-arg]
    class Meta:
        model = User
        fields = ["username", "email", "first_name", "last_name"]


class ProfileUpdateForm(forms.ModelForm):  # type: ignore[type-arg]
    class Meta:
        model = Profile
        fields = [
            "bio",
            "avatar",
            "birth_date",
            "gender",
            "email_notifications",
            "location",
        ]
        widgets = {
            "avatar": forms.FileInput(attrs={"accept": "image/*"}),
            "birth_date": forms.DateInput(attrs={"type": "date"}),
            "location": forms.TextInput(attrs={"placeholder": "City, country"}),
        }

        labels = {
            "avatar": "Your avatar",
            "birth_date": "Your birth date",
            "gender": "Gender",
            "email_notifications": "Receive news and updates to your email",
            "location": "Your location",
        }

        help_text = {
            "bio": "Please, input your name and surname",
            "birth_date": "Please, input your birth date",
        }
