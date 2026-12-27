"""
email_service.py — Vela SMTP Email Service
─────────────────────────────────────────────────
Replaces send_email_mock with a real SMTP sender + HTML templates.

Required env vars:
    SMTP_HOST       e.g. smtp.gmail.com / smtp.mailgun.org
    SMTP_PORT       default 587 (STARTTLS) — use 465 for SSL
    SMTP_USER       sender address / login
    SMTP_PASS       password or app-specific password
    EMAIL_FROM      display address, defaults to SMTP_USER
    EMAIL_FROM_NAME display name, default "Vela"
    APP_URL         frontend URL for links in emails

Optional:
    SMTP_USE_SSL    set to "true" to use SMTP_SSL instead of STARTTLS
"""

import os
import smtplib
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email.mime.application import MIMEApplication
from email.utils import formataddr
from typing import Optional, List, Tuple

logger = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────

SMTP_HOST     = os.getenv("SMTP_HOST", "")
SMTP_PORT     = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER     = os.getenv("SMTP_USER", "")
SMTP_PASS     = os.getenv("SMTP_PASS", "")
SMTP_USE_SSL  = os.getenv("SMTP_USE_SSL", "false").lower() == "true"
EMAIL_FROM    = os.getenv("EMAIL_FROM", SMTP_USER)
EMAIL_FROM_NAME = os.getenv("EMAIL_FROM_NAME", "Vela")
SMTP_TIMEOUT  = float(os.getenv("SMTP_TIMEOUT", "15"))      # seconds; a slow mail server must not hang a request


def app_url() -> str:
    """The address of the web app, for links in emails and share links.

    Uses APP_URL; otherwise the first CORS_ORIGINS entry (that *is* the frontend address);
    otherwise localhost for development. One resolver so every email agrees.
    """
    explicit = os.getenv("APP_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip() and o.strip() != "*"]
    if origins:
        return origins[0].rstrip("/")
    return "http://localhost:5173"


APP_URL = app_url()
if not os.getenv("APP_URL", "").strip() and APP_URL.startswith("http://localhost") \
        and os.getenv("ENVIRONMENT", "development").lower() in ("production", "staging"):
    logger.warning("[Email] APP_URL is not set: links in emails will point to %s. Set APP_URL to your frontend address.", APP_URL)


def invite_link(token: str) -> str:
    return f"{app_url()}/?invite_token={token}"


def reset_link(token: str) -> str:
    return f"{app_url()}/?reset_token={token}"


def verify_link(token: str) -> str:
    return f"{app_url()}/?verify_token={token}"


def is_configured() -> bool:
    """True when emails can actually be sent (otherwise they are only printed to the log)."""
    return bool(SMTP_HOST and SMTP_USER and SMTP_PASS)

# ── Base HTML template ────────────────────────────────────────────────────────

def _base_html(title: str, body_html: str) -> str:
    return f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{title}</title>
</head>
<body style="margin:0;padding:0;background:#f4f6fb;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f4f6fb;padding:40px 0;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="background:#fff;border-radius:16px;overflow:hidden;box-shadow:0 4px 24px rgba(0,0,0,.08);">

        <!-- Header -->
        <tr><td style="background:linear-gradient(135deg,#2563eb,#4f46e5);padding:32px 40px;">
          <h1 style="margin:0;color:#fff;font-size:24px;font-weight:700;letter-spacing:-.5px;">
            &#9698; Vela
          </h1>
        </td></tr>

        <!-- Body -->
        <tr><td style="padding:40px;">
          {body_html}
        </td></tr>

        <!-- Footer -->
        <tr><td style="background:#f8fafc;padding:24px 40px;border-top:1px solid #e2e8f0;">
          <p style="margin:0;color:#94a3b8;font-size:12px;text-align:center;">
            &copy; 2026 Vela &middot; You received this because you have an account on
            <a href="{APP_URL}" style="color:#2563eb;text-decoration:none;">{APP_URL}</a>
          </p>
        </td></tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""


def _btn(text: str, url: str) -> str:
    return f"""<a href="{url}" style="display:inline-block;margin:24px 0 8px;padding:14px 32px;
background:#2563eb;color:#fff;font-weight:600;font-size:15px;border-radius:10px;
text-decoration:none;">{text}</a>"""


def _h2(text: str) -> str:
    return f'<h2 style="margin:0 0 16px;font-size:22px;font-weight:700;color:#0f172a;">{text}</h2>'


def _p(text: str) -> str:
    return f'<p style="margin:0 0 12px;color:#475569;font-size:15px;line-height:1.6;">{text}</p>'


def _box(content: str) -> str:
    return f"""<div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;
padding:16px 20px;margin:16px 0;font-family:monospace;font-size:14px;color:#0f172a;
word-break:break-all;">{content}</div>"""


# ── Core sender ───────────────────────────────────────────────────────────────

def send_email(
    to_email:   str,
    subject:    str,
    html_body:  str,
    text_body:  Optional[str] = None,
) -> bool:
    """
    Send an email via SMTP.
    Falls back to console logging if SMTP_HOST is not configured.
    Returns True on success, False on failure.
    """
    if not SMTP_HOST or not SMTP_USER or not SMTP_PASS:
        logger.warning(
            f"[Email] SMTP not configured — printing to console.\n"
            f"  To: {to_email}\n  Subject: {subject}"
        )
        print(f"\n{'='*60}\nEMAIL (not sent — SMTP not configured)\n"
              f"To: {to_email}\nSubject: {subject}\n{'='*60}\n")
        return False

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"]    = formataddr((EMAIL_FROM_NAME, EMAIL_FROM))
        msg["To"]      = to_email

        if text_body:
            msg.attach(MIMEText(text_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))

        if SMTP_USE_SSL:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT) as server:
                server.login(SMTP_USER, SMTP_PASS)
                server.send_message(msg)
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT) as server:
                server.ehlo()
                server.starttls()
                server.login(SMTP_USER, SMTP_PASS)
                server.send_message(msg)

        logger.info(f"[Email] Sent '{subject}' → {to_email}")
        return True

    except Exception as exc:
        logger.error(f"[Email] Failed to send '{subject}' → {to_email}: {exc}", exc_info=True)
        return False


# ── Backwards-compatible drop-in for send_email_mock ─────────────────────────

def send_email_mock(to_email: str, subject: str, body: str) -> bool:
    """
    Drop-in replacement for the old send_email_mock.
    Sends a plain-text email via SMTP if configured, otherwise logs.
    """
    html = _base_html(subject, _p(body.replace("\n", "<br>")))
    return send_email(to_email, subject, html, text_body=body)


# ── Typed template senders ────────────────────────────────────────────────────

def send_welcome_email(to_email: str, org_name: str, api_key: Optional[str] = None) -> bool:
    """Sent after an org is registered. The API key is deliberately NOT included: email is not a safe place
    for a secret. It is shown once in the app when the organization is created."""
    html = _base_html("Welcome to Vela", f"""
        {_h2("Welcome to Vela! 🎉")}
        {_p(f"Your organisation <strong>{org_name}</strong> is ready.")}
        {_p("Sign in to connect your data and ask your first question. If you need an API key for integrations, you can find it in your organisation settings after signing in.")}
        {_btn("Go to Dashboard", app_url())}
    """)
    text = (
        f"Welcome to Vela!\n\n"
        f"Your organisation '{org_name}' is ready.\n\n"
        f"Sign in: {app_url()}\n\n"
        f"If you need an API key for integrations, you can find it in your organisation settings after signing in."
    )
    return send_email(to_email, f"Welcome to Vela — {org_name}", html, text)


def send_invite_email(
    to_email:   str,
    org_name:   str,
    role:       str,
    invite_url: str,
    invited_by: Optional[str] = None,
) -> bool:
    """Sent when a user is invited to an org."""
    role_label = role.replace("_", " ").title()
    inviter    = f"<strong>{invited_by}</strong>" if invited_by else "your team admin"
    footer_text = '<span style="color:#94a3b8;font-size:13px;">This link expires in 7 days. If you didn\'t expect this, you can safely ignore it.</span>'
    html = _base_html(f"You're invited to {org_name}", f"""
        {_h2(f"You've been invited to {org_name}")}
        {_p(f"You've been invited by {inviter} to join <strong>{org_name}</strong> on Vela as a <strong>{role_label}</strong>.")}
        {_btn("Accept Invitation", invite_url)}
        {_p(footer_text)}
    """)
    text = (
        f"You've been invited to {org_name} on Vela.\n\n"
        f"Role: {role_label}\n\n"
        f"Accept your invitation:\n{invite_url}\n\n"
        f"This link expires in 7 days."
    )
    return send_email(to_email, f"You're invited to {org_name} on Vela", html, text)


def send_password_reset_email(to_email: str, reset_url: str) -> bool:
    """Sent when a password reset is requested."""
    footer_text = '<span style="color:#94a3b8;font-size:13px;">This link expires in 1 hour. If you didn\'t request a password reset, you can safely ignore this email — your password won\'t change.</span>'
    html = _base_html("Reset your password", f"""
        {_h2("Reset your password")}
        {_p("We received a request to reset your Vela password. Click the button below to choose a new one.")}
        {_btn("Reset Password", reset_url)}
        {_p(footer_text)}
    """)
    text = (
        f"Reset your Vela password:\n{reset_url}\n\n"
        f"This link expires in 1 hour.\n"
        f"If you didn't request this, ignore this email."
    )
    return send_email(to_email, "Reset your Vela password", html, text)


def send_verification_email(to_email: str, verify_url: str) -> bool:
    """Sent after self sign-up so we know the address belongs to the person who registered."""
    footer_text = '<span style="color:#94a3b8;font-size:13px;">This link expires in 24 hours. If you didn\'t create a Vela account, you can safely ignore this email.</span>'
    html = _base_html("Confirm your email", f"""
        {_h2("Confirm your email address")}
        {_p("Thanks for signing up for Vela. Please confirm that this email address is yours.")}
        {_btn("Confirm email", verify_url)}
        {_p(footer_text)}
    """)
    text = (
        f"Confirm your email address for Vela:\n{verify_url}\n\n"
        f"This link expires in 24 hours. If you didn't create an account, ignore this email."
    )
    return send_email(to_email, "Confirm your email for Vela", html, text)


def send_password_changed_email(to_email: str) -> bool:
    """Sent after a password is changed or reset, so an unexpected change is noticed."""
    footer_text = '<span style="color:#94a3b8;font-size:13px;">If this was you, no action is needed.</span>'
    html = _base_html("Your password was changed", f"""
        {_h2("Your password was changed")}
        {_p("The password for your Vela account was just changed, and any other devices were signed out.")}
        {_p("<strong>If you did not do this</strong>, reset your password right away and contact your organisation admin.")}
        {_btn("Reset password", app_url() + "/auth")}
        {_p(footer_text)}
    """)
    text = (
        "The password for your Vela account was just changed, and other devices were signed out.\n\n"
        f"If you did not do this, reset your password now: {app_url()}/auth and contact your organisation admin."
    )
    return send_email(to_email, "Your Vela password was changed", html, text)


def send_alert_email(
    to_email:    str,
    rule_name:   str,
    metric:      str,
    current_val: float,
    threshold:   float,
    operator:    str,
    table_name:  str,
) -> bool:
    """Sent when an alert rule fires."""
    direction = "above" if operator in (">", ">=") else "below"
    html = _base_html(f"Alert: {rule_name}", f"""
        {_h2(f"⚠️ Alert: {rule_name}")}
        {_p(f"A threshold alert has been triggered for <strong>{metric}</strong> in <strong>{table_name}</strong>.")}
        <table style="width:100%;border-collapse:collapse;margin:20px 0;">
          <tr style="background:#fef3c7;">
            <td style="padding:12px 16px;border:1px solid #fde68a;border-radius:8px 0 0 8px;color:#92400e;font-weight:600;">Current value</td>
            <td style="padding:12px 16px;border:1px solid #fde68a;color:#92400e;font-size:18px;font-weight:700;">{current_val:,.2f}</td>
          </tr>
          <tr>
            <td style="padding:12px 16px;border:1px solid #e2e8f0;color:#64748b;">Threshold</td>
            <td style="padding:12px 16px;border:1px solid #e2e8f0;color:#0f172a;">{operator} {threshold:,.2f}</td>
          </tr>
        </table>
        {_btn("View Dashboard", APP_URL)}
    """)
    text = (
        f"Alert fired: {rule_name}\n\n"
        f"Metric: {metric} ({table_name})\n"
        f"Current value: {current_val:,.2f}\n"
        f"Threshold: {operator} {threshold:,.2f}\n\n"
        f"Dashboard: {APP_URL}"
    )
    return send_email(to_email, f"🚨 Alert: {rule_name}", html, text)


def send_scheduled_report_email(
    to_email:   str,
    query:      str,
    analysis:   str,
    frequency:  str,
) -> bool:
    """Sent for automated scheduled reports."""
    freq_label = frequency.title()
    # Convert newlines in analysis to <br> for HTML
    analysis_html = analysis.replace("\n", "<br>")
    footer_text = '<span style="color:#94a3b8;font-size:13px;">You\'re receiving this because you have a scheduled report set up. Manage your reports in the dashboard.</span>'
    html = _base_html(f"{freq_label} Report", f"""
        {_h2(f"📊 Your {freq_label} Report")}
        {_p(f'<strong>Query:</strong> {query}')}
        <div style="background:#f8fafc;border-left:4px solid #2563eb;padding:20px 24px;
            border-radius:0 10px 10px 0;margin:20px 0;color:#334155;font-size:14px;
            line-height:1.7;">{analysis_html}</div>
        {_btn("View Full Dashboard", APP_URL)}
        {_p(footer_text)}
    """)
    text = (
        f"{freq_label} Report\n\n"
        f"Query: {query}\n\n"
        f"{analysis}\n\n"
        f"Dashboard: {APP_URL}"
    )
    return send_email(to_email, f"📊 {freq_label} Report — Vela", html, text)


# ── Attachment support ────────────────────────────────────────────────────────

def send_email_with_attachments(
    to_email:    str,
    subject:     str,
    html_body:   str,
    attachments: List[dict],  # [{filename, data: bytes, mimetype}]
    text_body:   Optional[str] = None,
) -> bool:
    """
    Send an email with binary attachments.

    attachments: list of dicts with keys:
        filename (str)   — displayed filename in email client
        data     (bytes) — raw file bytes
        mimetype (str)   — e.g. "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    Falls back to console logging if SMTP not configured.
    """
    if not SMTP_HOST or not SMTP_USER or not SMTP_PASS:
        logger.warning(
            f"[Email] SMTP not configured — skipping attachment email.\n"
            f"  To: {to_email}\n  Subject: {subject}\n"
            f"  Attachments: {[a.get('filename') for a in attachments]}"
        )
        print(f"\n{'='*60}\nEMAIL WITH ATTACHMENTS (not sent — SMTP not configured)\n"
              f"To: {to_email}\nSubject: {subject}\n"
              f"Attachments: {[a.get('filename') for a in attachments]}\n{'='*60}\n")
        return False

    try:
        # mixed = can hold both html alternatives + attachments
        msg = MIMEMultipart("mixed")
        msg["Subject"] = subject
        msg["From"]    = formataddr((EMAIL_FROM_NAME, EMAIL_FROM))
        msg["To"]      = to_email

        # Body part (alternative = text + html)
        body_part = MIMEMultipart("alternative")
        if text_body:
            body_part.attach(MIMEText(text_body, "plain", "utf-8"))
        body_part.attach(MIMEText(html_body, "html", "utf-8"))
        msg.attach(body_part)

        # Attachments
        for att in attachments:
            filename = att.get("filename", "attachment")
            data     = att.get("data", b"")
            mimetype = att.get("mimetype", "application/octet-stream")

            main_type, sub_type = (mimetype.split("/", 1) + ["octet-stream"])[:2]

            part = MIMEBase(main_type, sub_type)
            part.set_payload(data)
            from email import encoders
            encoders.encode_base64(part)
            part.add_header(
                "Content-Disposition",
                "attachment",
                filename=filename,
            )
            msg.attach(part)

        if SMTP_USE_SSL:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT) as server:
                server.login(SMTP_USER, SMTP_PASS)
                server.send_message(msg)
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT) as server:
                server.ehlo()
                server.starttls()
                server.login(SMTP_USER, SMTP_PASS)
                server.send_message(msg)

        logger.info(
            f"[Email] Sent '{subject}' → {to_email} "
            f"with {len(attachments)} attachment(s)"
        )
        return True

    except Exception as exc:
        logger.error(
            f"[Email] Failed to send '{subject}' → {to_email}: {exc}",
            exc_info=True,
        )
        return False


def send_insight_alert_email(
    to_email:    str,
    org_name:    str,
    headline:    str,
    metric:      str,
    table_name:  str,
    change_pct:  float,
    explanation: str,
    recommended_action: Optional[str] = None,
) -> bool:
    """Sent when a high-severity proactive insight is detected."""
    direction   = "increased" if change_pct > 0 else "dropped"
    abs_pct     = abs(change_pct)
    color_badge = "#dc2626"   # red for high severity
    dashboard_url = f"{APP_URL}/insights"

    action_block = ""
    if recommended_action:
        action_block = (
            '<div style="background:#fffbeb;border:1px solid #fde68a;border-radius:10px;'
            'padding:16px 20px;margin:16px 0;">'
            '<p style="margin:0 0 4px;font-weight:600;color:#92400e;font-size:14px;">'
            "Recommended action"
            "</p>"
            f'<p style="margin:0;color:#78350f;font-size:14px;line-height:1.5;">'
            f"{recommended_action}"
            "</p></div>"
        )

    sign = "+" if change_pct > 0 else ""
    detected_p  = _p(f"A significant metric change has been detected in <strong>{org_name}</strong>.")
    footer_note = _p(
        '<span style="color:#94a3b8;font-size:13px;">'
        "You're receiving this because you have high-severity insights "
        "enabled for your organisation.</span>"
    )

    html = _base_html(f"High-Severity Insight: {headline}", f"""
        <div style="display:flex;align-items:center;gap:12px;margin-bottom:20px;">
          <span style="display:inline-block;padding:4px 12px;background:{color_badge};
              color:#fff;border-radius:9999px;font-size:12px;font-weight:700;
              letter-spacing:.5px;">HIGH SEVERITY</span>
        </div>
        {_h2(headline)}
        {detected_p}

        <table style="width:100%;border-collapse:collapse;margin:20px 0;">
          <tr style="background:#fef2f2;">
            <td style="padding:12px 16px;border:1px solid #fecaca;
                border-radius:8px 0 0 8px;color:#991b1b;font-weight:600;">
              Change
            </td>
            <td style="padding:12px 16px;border:1px solid #fecaca;
                color:#991b1b;font-size:18px;font-weight:700;">
              {sign}{change_pct:.1f}% — {metric} {direction}
            </td>
          </tr>
          <tr>
            <td style="padding:12px 16px;background:#f8fafc;border:1px solid #e2e8f0;
                color:#64748b;font-size:13px;">Table</td>
            <td style="padding:12px 16px;border:1px solid #e2e8f0;
                font-family:monospace;color:#0f172a;">{table_name}</td>
          </tr>
          <tr>
            <td style="padding:12px 16px;background:#f8fafc;border:1px solid #e2e8f0;
                color:#64748b;font-size:13px;">Column</td>
            <td style="padding:12px 16px;border:1px solid #e2e8f0;
                font-family:monospace;color:#0f172a;">{metric}</td>
          </tr>
        </table>

        <div style="background:#f8fafc;border-left:4px solid #dc2626;
            padding:16px 20px;border-radius:0 10px 10px 0;margin:16px 0;
            color:#334155;font-size:14px;line-height:1.6;">
          {explanation}
        </div>

        {action_block}
        {_btn("View in Dashboard", dashboard_url)}
        {footer_note}
    """)
    text = (
        f"HIGH SEVERITY INSIGHT — {org_name}\n\n"
        f"{headline}\n\n"
        f"Metric:  {metric} ({table_name})\n"
        f"Change:  {change_pct:+.1f}%  ({direction})\n\n"
        f"{explanation}\n\n"
        + (f"Recommended action:\n{recommended_action}\n\n" if recommended_action else "")
        + f"View in dashboard: {dashboard_url}"
    )
    return send_email(to_email, f"🚨 High-Severity Insight: {headline}", html, text)


def send_pipeline_completion_email(
    to_email:         str,
    pipeline_name:    str,
    stats:            dict,
    output_tables:    List[str],
    error_count:      int,
    attachments:      Optional[List[dict]] = None,
    app_url:          Optional[str]        = None,
) -> bool:
    """
    Notify a user that a pipeline DAG has finished executing.

    stats keys: total_time_ms, nodes_executed, error_rows_total
    attachments: list of {filename, data, mimetype} — optional export files
    """
    dash_url     = app_url or APP_URL
    ms           = stats.get("total_time_ms", 0)
    nodes        = stats.get("nodes_executed", 0)
    error_rows   = stats.get("error_rows_total", 0)
    duration_str = f"{ms/1000:.2f}s" if ms >= 1000 else f"{ms:.0f}ms"

    status_color = "#16a34a" if error_count == 0 else "#d97706"
    status_label = "✅ Completed" if error_count == 0 else "⚠️ Completed with warnings"

    tables_html = "".join(
        f'<li style="margin:4px 0;color:#0f172a;">{t}</li>'
        for t in output_tables
    ) or '<li style="color:#94a3b8;">No output tables written</li>'

    att_note = ""
    if attachments:
        names = ", ".join(a["filename"] for a in attachments)
        att_note = _p(f'<strong>Attached exports:</strong> {names}')

    html = _base_html(f"Pipeline complete — {pipeline_name}", f"""
        {_h2(f'Pipeline complete: {pipeline_name}')}
        <p style="margin:0 0 20px;font-size:22px;font-weight:700;color:{status_color};">{status_label}</p>

        <table style="width:100%;border-collapse:collapse;margin:0 0 20px;">
          <tr>
            <td style="padding:10px 16px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px 0 0 8px;color:#64748b;font-size:13px;">Duration</td>
            <td style="padding:10px 16px;border:1px solid #e2e8f0;font-weight:600;color:#0f172a;">{duration_str}</td>
          </tr>
          <tr>
            <td style="padding:10px 16px;background:#f8fafc;border:1px solid #e2e8f0;color:#64748b;font-size:13px;">Nodes executed</td>
            <td style="padding:10px 16px;border:1px solid #e2e8f0;font-weight:600;color:#0f172a;">{nodes}</td>
          </tr>
          <tr>
            <td style="padding:10px 16px;background:#f8fafc;border:1px solid #e2e8f0;color:#64748b;font-size:13px;">Error rows</td>
            <td style="padding:10px 16px;border:1px solid #e2e8f0;font-weight:600;color:{'#dc2626' if error_rows > 0 else '#16a34a'};">{error_rows}</td>
          </tr>
        </table>

        <p style="margin:0 0 8px;font-weight:600;color:#0f172a;">Output tables written:</p>
        <ul style="margin:0 0 20px;padding-left:20px;">{tables_html}</ul>

        {att_note}
        {_btn("Open Dashboard", dash_url)}
    """)

    text = (
        f"Pipeline '{pipeline_name}' completed.\n\n"
        f"Status:        {status_label}\n"
        f"Duration:      {duration_str}\n"
        f"Nodes run:     {nodes}\n"
        f"Error rows:    {error_rows}\n\n"
        f"Output tables: {', '.join(output_tables) or 'none'}\n\n"
        f"Dashboard: {dash_url}"
    )

    fn = send_email_with_attachments if attachments else send_email  # type: ignore
    kwargs = dict(
        to_email=to_email,
        subject=f"Pipeline complete — {pipeline_name}",
        html_body=html,
        text_body=text,
    )
    if attachments:
        kwargs["attachments"] = attachments  # type: ignore
        return send_email_with_attachments(**kwargs)  # type: ignore
    return send_email(**kwargs)  # type: ignore
