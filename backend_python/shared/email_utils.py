"""Email delivery helper for password reset using Resend API or SMTP."""

import json
import logging
import os
import smtplib
import urllib.request
from email.message import EmailMessage

logger = logging.getLogger("pulsetask.email")


def send_password_reset_email(to_email: str, reset_token: str) -> bool:
    """Send a password reset email via Resend or SMTP if configured; returns True if sent."""
    app_url = os.getenv("APP_PUBLIC_URL", "https://pulsetask-saas-1zgj-seven.vercel.app").rstrip("/")
    reset_link = f"{app_url}/?reset_token={reset_token}&email={to_email}"
    subject = "PulseTask Password Reset"
    body = (
        "You requested a password reset for your PulseTask account.\n\n"
        f"Use this single-use reset link (valid for 20 minutes):\n{reset_link}\n\n"
        f"Or enter this reset token manually: {reset_token}\n\n"
        "If you did not request this, you can safely ignore this email."
    )

    resend_key = os.getenv("RESEND_API_KEY", "").strip()
    from_email = os.getenv("EMAIL_FROM", "PulseTask <no-reply@pulsetask.app>").strip()
    if resend_key:
        try:
            payload = json.dumps({
                "from": from_email,
                "to": [to_email],
                "subject": subject,
                "text": body,
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.resend.com/emails",
                data=payload,
                headers={
                    "Authorization": f"Bearer {resend_key}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                if 200 <= resp.getcode() < 300:
                    return True
        except Exception as exc:
            logger.warning("Resend email delivery failed for %s: %s", to_email, exc)
            return False

    smtp_host = os.getenv("SMTP_HOST", "").strip()
    if smtp_host:
        smtp_port = int(os.getenv("SMTP_PORT", "587"))
        smtp_user = os.getenv("SMTP_USER", "").strip()
        smtp_pass = os.getenv("SMTP_PASS", "").strip()
        try:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = from_email
            msg["To"] = to_email
            msg.set_content(body)
            with smtplib.SMTP(smtp_host, smtp_port, timeout=8) as server:
                server.starttls()
                if smtp_user and smtp_pass:
                    server.login(smtp_user, smtp_pass)
                server.send_message(msg)
            return True
        except Exception as exc:
            logger.warning("SMTP email delivery failed for %s: %s", to_email, exc)
            return False

    logger.info("Password reset requested for %s, but no RESEND_API_KEY or SMTP_HOST is configured.", to_email)
    return False
