import datetime
import html
from pathlib import Path

from open_webui.utils.builtin_tools import _send_via_smtp

_FAVICON_PATH = Path(__file__).resolve().parents[1] / "static" / "favicon-96x96.png"


def _send_app_email(
    config,
    reply_to: str | None,
    to: list[str],
    subject: str,
    body: str,
    html_body: str,
    favicon: bytes | None,
) -> tuple[bool, str]:
    """Send from the app's sender address; replies go to ``reply_to`` or the sender."""
    from_email = (getattr(config, "EMAIL_TOOL_FROM_EMAIL", "") or "").strip()
    return _send_via_smtp(
        (getattr(config, "EMAIL_TOOL_SMTP_HOST", "") or "").strip(),
        int(getattr(config, "EMAIL_TOOL_SMTP_PORT", 465) or 465),
        (getattr(config, "EMAIL_TOOL_SMTP_USERNAME", "") or "").strip(),
        (getattr(config, "EMAIL_TOOL_SMTP_PASSWORD", "") or "").strip(),
        bool(getattr(config, "EMAIL_TOOL_SMTP_USE_TLS", True)),
        "Weather Skills",
        from_email,
        reply_to or from_email,
        to,
        subject,
        body,
        html=html_body,
        inline_images=[("favicon", favicon, "png")] if favicon else None,
    )


class EmailError(Exception):
    def __init__(self, message: str, saved: bool = False):
        super().__init__(message)
        self.saved = saved


def smtp_is_configured(config) -> str:
    host = (getattr(config, "EMAIL_TOOL_SMTP_HOST", "") or "").strip()
    username = (getattr(config, "EMAIL_TOOL_SMTP_USERNAME", "") or "").strip()
    password = (getattr(config, "EMAIL_TOOL_SMTP_PASSWORD", "") or "").strip()
    from_email = (getattr(config, "EMAIL_TOOL_FROM_EMAIL", "") or "").strip()
    missing = []
    if not host:
        missing.append("EMAIL_TOOL_SMTP_HOST")
    if not username:
        missing.append("EMAIL_TOOL_SMTP_USERNAME")
    if not password:
        missing.append("EMAIL_TOOL_SMTP_PASSWORD")
    if not from_email:
        missing.append("EMAIL_TOOL_FROM_EMAIL")
    if missing:
        return f"Email delivery is not configured (missing {', '.join(missing)})."
    return ""


def invite_link(config, token: str) -> str:
    base = (getattr(config, "WEBUI_URL", "") or "").rstrip("/")
    return f"{base}/auth/invite?token={token}"


def _favicon_png() -> bytes | None:
    if not _FAVICON_PATH.is_file():
        return None
    return _FAVICON_PATH.read_bytes()


_ASSISTANCE = (
    "Please reply to this email or send a message to help@weather-skills.org "
    "if you need assistance."
)


def _email_html(lead: str, link_label: str, link: str, note: str, show_icon: bool) -> str:
    icon = ""
    if show_icon:
        icon = (
            '<img src="cid:favicon" width="48" height="48" alt="Weather Skills" '
            'style="border-radius:12px;display:block;margin:0 0 16px;" />'
        )
    safe_link = html.escape(link, quote=True)
    return (
        '<div style="font-family:Helvetica,Arial,sans-serif;color:#1c1917;font-size:16px;line-height:1.5;">'
        f"{icon}"
        f"<p>{html.escape(lead)}</p>"
        f'<p><a href="{safe_link}">{html.escape(link_label)}</a></p>'
        f'<p style="color:#57534e;font-size:14px;">{html.escape(note)}</p>'
        f"<p>{html.escape(_ASSISTANCE)}</p>"
        f'<p style="color:#a8a29e;font-size:12px;">{safe_link}</p>'
        "</div>"
    )


def deliver_invite_email(
    config,
    to: str,
    kind: str,
    token: str,
    organization_name: str = "",
    expires_at: int = 0,
    inviter_name: str = "",
) -> None:
    missing = smtp_is_configured(config)
    if missing:
        raise EmailError(missing, saved=False)

    app_name = "Weather Skills"
    link = invite_link(config, token)
    expiry = datetime.datetime.fromtimestamp(
        expires_at, datetime.timezone.utc
    ).strftime("%B %d, %Y")
    inviter = (inviter_name or "").strip() or "Someone"
    if kind == "organization":
        subject = f"Invitation to the {organization_name} organization on {app_name}"
        lead = f"{inviter} has invited you to the {organization_name} organization on {app_name}."
        link_label = "Open this link to accept the invitation"
    else:
        subject = f"Invitation to create an account on {app_name}"
        lead = f"{inviter} has invited you to create an account on {app_name}."
        link_label = "Open this link to create your account"
    body = (
        f"{lead}\n\n{link_label}:\n{link}\n\n"
        f"This invitation expires on {expiry}.\n\n{_ASSISTANCE}"
    )
    favicon = _favicon_png()
    html_body = _email_html(
        lead, link_label, link, f"This invitation expires on {expiry}.", show_icon=favicon is not None
    )

    ok, err = _send_app_email(
        config, None, [to], subject, body, html_body, favicon
    )
    if not ok:
        raise EmailError(
            f"Invitation saved, but the email could not be sent. Use Resend. ({err})",
            saved=True,
        )


def password_reset_link(config, token: str) -> str:
    # Built from WEBUI_URL, never the request's Host header. The token goes in
    # the fragment so it never reaches server logs or a Referer header.
    base = (getattr(config, "WEBUI_URL", "") or "").rstrip("/")
    return f"{base}/auth/reset#token={token}"


def deliver_password_reset_email(config, to: str, token: str) -> tuple[bool, str]:
    link = password_reset_link(config, token)
    lead = "Someone asked to reset the password for your Weather Skills account. If it wasn't you, ignore this email; your password stays the same."
    link_label = "Open this link to choose a new password"
    note = "This link expires in 1 hour and works once."
    body = f"{lead}\n\n{link_label}:\n{link}\n\n{note}\n\n{_ASSISTANCE}"
    favicon = _favicon_png()
    html_body = _email_html(lead, link_label, link, note, show_icon=favicon is not None)
    return _send_app_email(
        config, None, [to], "Reset your Weather Skills password", body, html_body, favicon
    )


def deliver_password_changed_email(config, to: str) -> tuple[bool, str]:
    link = (getattr(config, "WEBUI_URL", "") or "").rstrip("/") + "/auth"
    lead = "The password for your Weather Skills account was just reset, and every browser and device signed in to it was signed out."
    link_label = "Sign in with your new password"
    note = "If you didn't do this, reset your password again right away and contact us."
    body = f"{lead}\n\n{link_label}:\n{link}\n\n{note}\n\n{_ASSISTANCE}"
    favicon = _favicon_png()
    html_body = _email_html(lead, link_label, link, note, show_icon=favicon is not None)
    return _send_app_email(
        config, None, [to], "Your Weather Skills password was changed", body, html_body, favicon
    )


def deliver_signup_alert(
    config,
    admin_emails: list[str],
    name: str,
    email: str,
    description: str,
) -> None:
    missing = smtp_is_configured(config)
    if missing:
        raise EmailError(missing, saved=False)

    recipients = []
    seen = set()
    for raw in admin_emails:
        addr = (raw or "").strip().lower()
        if addr and addr not in seen:
            seen.add(addr)
            recipients.append(addr)
    if not recipients:
        return

    app_name = "Weather Skills"
    person = (name or "").strip() or email
    subject = f"New signup on {app_name}: {person}"
    body = (
        f"{person} signed up for {app_name}.\n\n"
        f"Name: {person}\n"
        f"Email: {email}\n\n"
        f"Description:\n{description}"
    )
    base = (getattr(config, "WEBUI_URL", "") or "").rstrip("/")
    admin_url = f"{base}/admin/users" if base else ""
    if admin_url:
        body = f"{body}\n\nReview users:\n{admin_url}"
    favicon = _favicon_png()
    html_body = (
        '<div style="font-family:Helvetica,Arial,sans-serif;color:#1c1917;font-size:16px;line-height:1.5;">'
        + (
            '<img src="cid:favicon" width="48" height="48" alt="Weather Skills" '
            'style="border-radius:12px;display:block;margin:0 0 16px;" />'
            if favicon
            else ""
        )
        + f"<p><strong>{html.escape(person)}</strong> signed up for {html.escape(app_name)}.</p>"
        + "<p>"
        + f"Name: {html.escape(person)}<br>"
        + f"Email: {html.escape(email)}"
        + "</p>"
        + f"<p>Description:</p><p>{html.escape(description)}</p>"
        + (
            f'<p><a href="{html.escape(admin_url, quote=True)}">Review users</a></p>'
            if admin_url
            else ""
        )
        + "</div>"
    )

    ok, err = _send_app_email(
        config, email, recipients, subject, body, html_body, favicon
    )
    if not ok:
        raise EmailError(f"Signup alert could not be sent. ({err})", saved=False)


def deliver_signup_approval(
    config,
    to: str,
    approver_name: str,
    help_email: str,
) -> None:
    missing = smtp_is_configured(config)
    if missing:
        raise EmailError(missing, saved=False)
    recipient = (to or "").strip().lower()
    if not recipient:
        return

    app_name = "Weather Skills"
    approver = (approver_name or "").strip() or "An administrator"
    help_addr = (help_email or "").strip()
    base = (getattr(config, "WEBUI_URL", "") or "").rstrip("/")
    sign_in = base or app_name
    subject = f"Welcome to {app_name}"
    training = "🌦️ Weather Skills Training"
    training_url = "https://rhizaresearch.notion.site/weather-skills-training"
    body = (
        f"Welcome to {app_name}! {approver} approved your signup request. "
        f"You can now sign in at {sign_in}.\n\n"
        f"Get started: Take our self-paced training to learn how to get the most out of the tool: {training} ({training_url})\n\n"
        f"Stay in the loop: You’ve been added to the {app_name} newsletter. "
        "It goes out every two weeks with updates on new features, bug fixes, and more. "
        "You can unsubscribe at any time.\n\n"
        f"If you have further questions, please reach out to {help_addr}."
    )
    favicon = _favicon_png()
    sign_in_html = (
        f'<a href="{html.escape(base, quote=True)}">{html.escape(base)}</a>'
        if base
        else html.escape(app_name)
    )
    html_body = (
        '<div style="font-family:Helvetica,Arial,sans-serif;color:#1c1917;font-size:16px;line-height:1.5;">'
        + (
            '<img src="cid:favicon" width="48" height="48" alt="Weather Skills" '
            'style="border-radius:12px;display:block;margin:0 0 16px;" />'
            if favicon
            else ""
        )
        + f"<p>Welcome to {html.escape(app_name)}! {html.escape(approver)} approved your signup request. "
        + f"You can now sign in at {sign_in_html}.</p>"
        + "<p><strong>Get started:</strong> Take our self-paced training to learn how to get the most out of the tool: "
        + f'<a href="{training_url}">{html.escape(training)}</a></p>'
        + f"<p><strong>Stay in the loop:</strong> You’ve been added to the {html.escape(app_name)} newsletter. "
        + "It goes out every two weeks with updates on new features, bug fixes, and more. "
        + "You can unsubscribe at any time.</p>"
        + f"<p>If you have further questions, please reach out to {html.escape(help_addr)}.</p></div>"
    )

    ok, err = _send_app_email(
        config, help_addr or from_email, [recipient], subject, body, html_body, favicon
    )
    if not ok:
        raise EmailError(f"Signup approval could not be sent. ({err})", saved=False)


def deliver_credit_request(
    config,
    admin_emails: list[str],
    requester_name: str,
    requester_email: str,
    organization_name: str,
    limit_label: str,
    used: float,
    limit: float | None,
    requested: float | None,
    reason: str,
    review_path: str,
) -> None:
    """Email the admins who can raise a limit that a user asked for more credits."""
    missing = smtp_is_configured(config)
    if missing:
        raise EmailError(missing, saved=False)
    if not admin_emails:
        raise EmailError("No admin can receive this request.", saved=False)

    app_name = "Weather Skills"
    person = (requester_name or "").strip() or requester_email
    used_text = f"{used:.2f}"
    limit_text = f"{limit:.2f}" if limit is not None else "none"
    requested_text = f"{requested:.2f}" if requested is not None else "not specified"
    subject = f"Credit increase request for {organization_name} on {app_name}"
    lead = f"{person} asked for more credits in the {organization_name} organization."
    details = [
        ("Name", person),
        ("Email", requester_email),
        ("Organization", organization_name),
        ("Limit reached", limit_label),
        ("Used this month", f"{used_text} of {limit_text} credits"),
        ("Additional credits requested", requested_text),
    ]
    base = (getattr(config, "WEBUI_URL", "") or "").rstrip("/")
    review_url = f"{base}{review_path}" if base else ""

    body = lead + "\n\n" + "\n".join(f"{k}: {v}" for k, v in details)
    body += f"\n\nReason:\n{reason}"
    if review_url:
        body += f"\n\nChange the limit:\n{review_url}"

    favicon = _favicon_png()
    html_body = (
        '<div style="font-family:Helvetica,Arial,sans-serif;color:#1c1917;font-size:16px;line-height:1.5;">'
        + (
            '<img src="cid:favicon" width="48" height="48" alt="Weather Skills" '
            'style="border-radius:12px;display:block;margin:0 0 16px;" />'
            if favicon
            else ""
        )
        + f"<p>{html.escape(lead)}</p>"
        + "<p>"
        + "<br>".join(f"{html.escape(k)}: {html.escape(v)}" for k, v in details)
        + "</p>"
        + f'<p>Reason:</p><p style="white-space:pre-wrap;">{html.escape(reason)}</p>'
        + (
            f'<p><a href="{html.escape(review_url, quote=True)}">Change the limit</a></p>'
            if review_url
            else ""
        )
        + "</div>"
    )

    ok, err = _send_app_email(
        config, requester_email, admin_emails, subject, body, html_body, favicon
    )
    if not ok:
        raise EmailError(
            f"The request could not be sent. ({err})", saved=False
        )


def deliver_feedback(
    config,
    help_email: str,
    name: str,
    email: str,
    subject: str,
    description: str,
    chat_id: str = "",
) -> None:
    """Email a user's feedback to the help address; replies go to the user."""
    missing = smtp_is_configured(config)
    if missing:
        raise EmailError(missing, saved=False)

    person = (name or "").strip() or email
    sent_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    base = (getattr(config, "WEBUI_URL", "") or "").rstrip("/")
    chat = f"{base}/c/{chat_id}" if chat_id and base else chat_id
    details = [("Time", sent_at), ("Name", person), ("Email", email)]
    if chat:
        details.append(("Chat", chat))

    body = "\n".join(f"{k}: {v}" for k, v in details) + f"\n\n{description}"
    html_body = (
        '<div style="font-family:Helvetica,Arial,sans-serif;color:#1c1917;font-size:16px;line-height:1.5;">'
        + "<p>"
        + "<br>".join(f"{html.escape(k)}: {html.escape(v)}" for k, v in details)
        + "</p>"
        + f'<p style="white-space:pre-wrap;">{html.escape(description)}</p>'
        + "</div>"
    )

    ok, err = _send_app_email(
        config, email, [help_email], subject, body, html_body, None
    )
    if not ok:
        raise EmailError(f"Feedback could not be sent. ({err})", saved=False)
