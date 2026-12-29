from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import identify_hasher
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image


User = get_user_model()


class AuthenticationTests(TestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username="existing",
            email="existing@example.com",
            password="SecurePass123!",
        )

    def test_registration_creates_user_and_redirects_to_login(self) -> None:
        response = self.client.post(
            reverse("register"),
            {
                "username": "new-user",
                "email": "new@example.com",
                "password1": "SafePass123!word",
                "password2": "SafePass123!word",
            },
        )

        self.assertRedirects(response, reverse("login"))
        user = User.objects.get(username="new-user")
        self.assertTrue(user.check_password("SafePass123!word"))
        self.assertNotEqual(user.password, "SafePass123!word")
        second_user = User.objects.create_user(
            username="another-user",
            email="another@example.com",
            password="SafePass123!word",
        )
        self.assertTrue(second_user.check_password("SafePass123!word"))
        first_hasher = identify_hasher(user.password)
        second_hasher = identify_hasher(second_user.password)
        self.assertNotEqual(
            first_hasher.decode(user.password)["salt"],
            second_hasher.decode(second_user.password)["salt"],
        )
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_registration_rejects_duplicate_username_and_email(self) -> None:
        duplicate_username = self.client.post(
            reverse("register"),
            {
                "username": self.user.username,
                "email": "different@example.com",
                "password1": "SafePass123!word",
                "password2": "SafePass123!word",
            },
        )
        self.assertEqual(duplicate_username.status_code, 200)
        self.assertContains(
            duplicate_username, "A user with that username already exists"
        )

        duplicate_email = self.client.post(
            reverse("register"),
            {
                "username": "another-user",
                "email": "EXISTING@example.com",
                "password1": "SafePass123!word",
                "password2": "SafePass123!word",
            },
        )
        self.assertEqual(duplicate_email.status_code, 200)
        self.assertContains(
            duplicate_email, "An account with this email already exists"
        )

    def test_registration_rejects_mismatched_passwords(self) -> None:
        response = self.client.post(
            reverse("register"),
            {
                "username": "new-user",
                "email": "new@example.com",
                "password1": "SafePass123!word",
                "password2": "DifferentPass123!",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("password2", response.context["form"].errors)
        self.assertContains(response, "The two password fields")

    def test_login_accepts_valid_credentials_and_redirects_to_workspace(self) -> None:
        response = self.client.post(
            reverse("login"),
            {"username": self.user.username, "password": "SecurePass123!"},
        )

        self.assertRedirects(response, reverse("submission_list"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.user.pk)

    def test_login_rejects_invalid_credentials_and_redirects_authenticated_users(
        self,
    ) -> None:
        response = self.client.post(
            reverse("login"),
            {"username": self.user.username, "password": "incorrect"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Please enter a correct username and password")

        self.client.force_login(self.user)
        response = self.client.get(reverse("login"))
        self.assertRedirects(response, reverse("submission_list"))

    def test_login_uses_next_only_for_safe_redirects(self) -> None:
        response = self.client.post(
            f"{reverse('login')}?next=/private/",
            {"username": self.user.username, "password": "SecurePass123!"},
        )
        self.assertRedirects(response, "/private/", fetch_redirect_response=False)

        self.client.logout()
        response = self.client.post(
            f"{reverse('login')}?next=https://example.com/",
            {"username": self.user.username, "password": "SecurePass123!"},
        )
        self.assertRedirects(response, reverse("submission_list"))

    def test_logout_requires_post_and_clears_session(self) -> None:
        self.client.force_login(self.user)

        response = self.client.get(reverse("logout"))
        self.assertEqual(response.status_code, 405)

        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_logout_post_requires_csrf_token(self) -> None:
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)

        rejected = client.post(reverse("logout"))
        self.assertEqual(rejected.status_code, 403)

        home = client.get(reverse("home"))
        token = client.cookies["csrftoken"].value
        accepted = client.post(
            reverse("logout"),
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(home.status_code, 200)
        self.assertRedirects(accepted, reverse("login"))

    def test_home_requires_authentication_and_displays_username(self) -> None:
        response = self.client.get(reverse("home"))
        self.assertRedirects(response, f"{reverse('login')}?next=/")

        self.client.force_login(self.user)
        response = self.client.get(reverse("home"))
        self.assertContains(response, self.user.username)
        self.assertContains(response, "You are signed in")
        self.assertContains(response, 'action="/logout/"')

    def test_profile_is_reachable_from_the_workspace(self) -> None:
        response = self.client.get(reverse("profile"))
        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('profile')}",
        )

        self.client.force_login(self.user)
        workspace = self.client.get(reverse("submission_list"))
        self.assertContains(workspace, reverse("profile"))
        self.assertContains(workspace, "Profile")

        response = self.client.get(reverse("profile"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Save profile")
        self.assertContains(response, "Change your password")

    def test_profile_photo_can_be_uploaded_and_is_served_privately(self) -> None:
        image_buffer = BytesIO()
        Image.new("RGB", (1, 1), color="blue").save(image_buffer, format="PNG")
        image_content = image_buffer.getvalue()
        image_buffer.close()
        self.client.force_login(self.user)

        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                response = self.client.post(
                    reverse("profile"),
                    {
                        "username": self.user.username,
                        "email": self.user.email,
                        "first_name": "",
                        "last_name": "",
                        "bio": "",
                        "avatar": SimpleUploadedFile(
                            "profile.png", image_content, content_type="image/png"
                        ),
                        "birth_date": "",
                        "gender": "",
                        "email_notifications": "on",
                        "location": "",
                    },
                    follow=True,
                )
                self.assertRedirects(response, reverse("profile"))
                self.assertContains(response, "Profile has been updated!")

                profile_page = self.client.get(reverse("profile"))
                self.assertContains(profile_page, 'alt="Current profile photo"')
                self.assertContains(profile_page, reverse("profile_avatar"))

                photo_response = self.client.get(reverse("profile_avatar"))
                self.assertEqual(photo_response.status_code, 200)
                self.assertEqual(photo_response["Content-Type"], "image/png")
                profile = User.objects.get(pk=self.user.pk).profile
                with profile.avatar.open("rb") as uploaded_photo:
                    self.assertEqual(uploaded_photo.read(), image_content)

                self.client.logout()
                protected_response = self.client.get(reverse("profile_avatar"))
                self.assertRedirects(
                    protected_response,
                    f"{reverse('login')}?next={reverse('profile_avatar')}",
                )


class PasswordResetTests(TestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username="password-user",
            email="password@example.com",
            password="OldPassword123!",
        )

    def test_password_reset_email_token_and_single_use(self) -> None:
        response = self.client.post(
            reverse("password_reset"),
            {"email": self.user.email},
        )

        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("password@example.com", mail.outbox[0].to)
        self.assertEqual(mail.outbox[0].subject, "Password reset")

        reset_url = mail.outbox[0].body.splitlines()[1].strip()
        response = self.client.get(reset_url, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="new_password1"')

        confirm_path = response.request["PATH_INFO"]
        response = self.client.post(
            confirm_path,
            {
                "new_password1": "BrandNewPass123!",
                "new_password2": "BrandNewPass123!",
            },
        )
        self.assertRedirects(response, reverse("password_reset_complete"))
        self.assertTrue(
            User.objects.get(pk=self.user.pk).check_password("BrandNewPass123!")
        )

        self.client.logout()
        login_response = self.client.post(
            reverse("login"),
            {"username": self.user.username, "password": "BrandNewPass123!"},
        )
        self.assertRedirects(login_response, reverse("submission_list"))

        self.client.logout()
        response = self.client.get(confirm_path)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already been used")
        self.assertFalse(
            User.objects.get(pk=self.user.pk).check_password("OldPassword123!")
        )

    def test_password_reset_does_not_disclose_unknown_email(self) -> None:
        existing_response = self.client.post(
            reverse("password_reset"),
            {"email": self.user.email},
        )
        unknown_response = self.client.post(
            reverse("password_reset"),
            {"email": "unknown@example.com"},
        )

        self.assertRedirects(existing_response, reverse("password_reset_done"))
        self.assertRedirects(unknown_response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)

    def test_password_reset_form_errors_are_rendered(self) -> None:
        response = self.client.post(
            reverse("password_reset"),
            {"email": "not-an-email"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Enter a valid email address")

    def test_password_change_uses_django_validation_and_keeps_user_signed_in(
        self,
    ) -> None:
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("password_change"),
            {
                "old_password": "OldPassword123!",
                "new_password1": "A different secure password 456!",
                "new_password2": "A different secure password 456!",
            },
        )

        self.assertRedirects(response, reverse("password_change_done"))
        self.assertTrue(
            User.objects.get(pk=self.user.pk).check_password(
                "A different secure password 456!"
            )
        )
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.user.pk)

    def test_auth_pages_include_centered_stylesheet(self) -> None:
        for url_name in ("register", "login", "password_reset", "password_change"):
            with self.subTest(url_name=url_name):
                if url_name == "password_change":
                    self.client.force_login(self.user)
                response = self.client.get(reverse(url_name))
                self.assertContains(response, "accounts/auth.css")
                self.assertContains(response, "csrfmiddlewaretoken")
