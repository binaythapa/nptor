import re
import smtplib
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import UserProfile

User = get_user_model()


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class RegistrationEmailHardeningTests(TestCase):
    def setUp(self):
        self.register_url = reverse("accounts:register")
        self.verify_url = reverse("accounts:verify-registration-otp")
        self.success_url = reverse("accounts:registration-success")
        self.valid_payload = {
            "first_name": "Test",
            "last_name": "Student",
            "email": "regstudent@example.com",
            "country": "NP",
            "phone": "9800000001",
            "accepted_policy": "on",
        }

    def _extract_otp_from_email(self, message):
        html_body = "".join(content for content, mimetype in message.alternatives if mimetype == "text/html")
        match = re.search(r">\s*(\d{6})\s*<", html_body) or re.search(r"\b(\d{6})\b", f"{message.body}\n{html_body}")
        self.assertIsNotNone(match)
        return match.group(1)

    def test_email_timeout_is_configured_positive_int(self):
        self.assertIsInstance(settings.EMAIL_TIMEOUT, int)
        self.assertGreater(settings.EMAIL_TIMEOUT, 0)

    def test_successful_registration_and_otp_verification_dispatches_locmem_emails(self):
        response = self.client.post(self.register_url, self.valid_payload)
        self.assertRedirects(response, self.verify_url)

        user = User.objects.get(email="regstudent@example.com")
        self.assertFalse(user.is_active)
        self.assertEqual(self.client.session.get("registration_user_id"), user.id)
        self.assertEqual(len(mail.outbox), 1)

        otp_code = self._extract_otp_from_email(mail.outbox[0])

        verify_response = self.client.post(
            self.verify_url,
            {"otp": otp_code},
        )
        self.assertRedirects(verify_response, self.success_url)

        user.refresh_from_db()
        profile = UserProfile.objects.get(user=user)
        self.assertTrue(user.is_active)
        self.assertTrue(profile.email_verified)
        self.assertNotIn("registration_user_id", self.client.session)
        self.assertEqual(len(mail.outbox), 2)

    def test_registration_otp_smtp_failure_new_user_renders_error_and_logs_safely(self):
        with (
            patch(
                "accounts.views.register.create_registration_otp",
                side_effect=smtplib.SMTPServerDisconnected("Connection unexpectedly closed"),
            ),
            self.assertLogs("django", level="ERROR") as captured_logs,
        ):
            response = self.client.post(self.register_url, self.valid_payload)

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Unable to send verification code right now. Please try again in a few moments.",
        )
        self.assertNotIn("registration_user_id", self.client.session)
        user = User.objects.get(email="regstudent@example.com")
        log_output = "\n".join(captured_logs.output)
        self.assertIn(f"user_id={user.pk}", log_output)
        self.assertIn("SMTPServerDisconnected", log_output)
        self.assertNotIn("regstudent@example.com", log_output)

    def test_registration_otp_smtp_failure_existing_inactive_user_renders_error_and_logs_safely(self):
        existing_user = User.objects.create_user(
            username="regstudent@example.com",
            email="regstudent@example.com",
            first_name="Existing",
            last_name="Inactive",
            is_active=False,
        )
        UserProfile.objects.update_or_create(
            user=existing_user,
            defaults={
                "country": "NP",
                "phone": "9800000001",
                "email_verified": False,
            },
        )

        with (
            patch(
                "accounts.views.register.create_registration_otp",
                side_effect=smtplib.SMTPServerDisconnected("Connection unexpectedly closed"),
            ),
            self.assertLogs("django", level="ERROR") as captured_logs,
        ):
            response = self.client.post(self.register_url, self.valid_payload)

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Unable to send verification code right now. Please try again in a few moments.",
        )
        self.assertNotIn("registration_user_id", self.client.session)
        log_output = "\n".join(captured_logs.output)
        self.assertIn(f"user_id={existing_user.pk}", log_output)
        self.assertIn("SMTPServerDisconnected", log_output)
        self.assertNotIn("regstudent@example.com", log_output)

    def test_welcome_email_smtp_failure_preserves_activation_and_logs_safely(self):
        response = self.client.post(self.register_url, self.valid_payload)
        self.assertRedirects(response, self.verify_url)
        user = User.objects.get(email="regstudent@example.com")
        otp_code = self._extract_otp_from_email(mail.outbox[0])

        with (
            patch(
                "accounts.views.register.send_registration_success_email",
                side_effect=smtplib.SMTPServerDisconnected("Connection unexpectedly closed"),
            ),
            self.assertLogs("django", level="ERROR") as captured_logs,
        ):
            verify_response = self.client.post(
                self.verify_url,
                {"otp": otp_code},
            )

        self.assertRedirects(verify_response, self.success_url)
        user.refresh_from_db()
        profile = UserProfile.objects.get(user=user)
        self.assertTrue(user.is_active)
        self.assertTrue(profile.email_verified)
        self.assertNotIn("registration_user_id", self.client.session)
        self.assertEqual(len(mail.outbox), 1)
        log_output = "\n".join(captured_logs.output)
        self.assertIn(f"user_id={user.pk}", log_output)
        self.assertIn("SMTPServerDisconnected", log_output)
        self.assertNotIn("regstudent@example.com", log_output)
        self.assertNotIn(otp_code, log_output)
