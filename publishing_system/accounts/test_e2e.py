from typing import Any

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TestCase
from django.urls import reverse


User = get_user_model()


class AuthenticationEndToEndTests(TestCase):
    def setUp(self) -> None:
        self.client = Client(enforce_csrf_checks=True)

    def post_with_csrf(self, url: str, data: dict[str, Any]) -> Any:
        token = self.client.cookies["csrftoken"].value
        return self.client.post(url, data, HTTP_X_CSRFTOKEN=token)

    def test_registration_login_logout_and_password_recovery_journey(self) -> None:
        register_url = reverse("register")
        response = self.client.get(register_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "<form", html=False)

        response = self.post_with_csrf(
            register_url,
            {
                "username": "journey-user",
                "email": "journey@example.com",
                "password1": "InitialPass123!safe",
                "password2": "InitialPass123!safe",
            },
        )
        self.assertRedirects(response, reverse("login"))
        user = User.objects.get(username="journey-user")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertNotIn("_auth_user_id", self.client.session)

        login_url = reverse("login")
        self.client.get(login_url)
        response = self.post_with_csrf(
            login_url,
            {"username": user.username, "password": "InitialPass123!safe"},
        )
        self.assertRedirects(response, reverse("submission_list"))
        self.assertContains(
            self.client.get(reverse("submission_list")),
            "Submissions",
        )

        response = self.post_with_csrf(reverse("logout"), {})
        self.assertRedirects(response, reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)
        response = self.client.get(reverse("home"))
        self.assertRedirects(response, f"{reverse('login')}?next=/")

        reset_url = reverse("password_reset")
        self.client.get(reset_url)
        response = self.post_with_csrf(
            reset_url,
            {"email": user.email},
        )
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(user.email, mail.outbox[0].to)

        emailed_reset_url = mail.outbox[0].body.splitlines()[1].strip()
        response = self.client.get(emailed_reset_url, follow=True)
        self.assertEqual(response.status_code, 200)
        confirm_path = response.request["PATH_INFO"]
        response = self.post_with_csrf(
            confirm_path,
            {
                "new_password1": "RecoveredPass123!safe",
                "new_password2": "RecoveredPass123!safe",
            },
        )
        self.assertRedirects(response, reverse("password_reset_complete"))
        user.refresh_from_db()
        self.assertTrue(user.check_password("RecoveredPass123!safe"))
        self.assertFalse(user.check_password("InitialPass123!safe"))

        self.client.get(login_url)
        response = self.post_with_csrf(
            login_url,
            {"username": user.username, "password": "RecoveredPass123!safe"},
        )
        self.assertRedirects(response, reverse("submission_list"))
        self.assertContains(
            self.client.get(reverse("submission_list")),
            "Submissions",
        )
