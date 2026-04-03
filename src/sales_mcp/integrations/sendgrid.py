"""
integrations/sendgrid.py — Async SendGrid Email API client.

Sends transactional emails to prospects via the SendGrid v3 Mail Send API.
Supports both plain-text/HTML bodies and SendGrid Dynamic Templates
(template_id + dynamic_data).

All requests use httpx for non-blocking I/O.
"""

import logging
from typing import Any

import httpx

from sales_mcp.config import config

logger = logging.getLogger(__name__)

_SENDGRID_API_BASE = "https://api.sendgrid.com/v3"


class SendGridClient:
    """Async client for the SendGrid Email API."""

    def __init__(self) -> None:
        self._http: httpx.AsyncClient | None = None

    async def _get_http(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(
                base_url=_SENDGRID_API_BASE,
                timeout=config.http_timeout_seconds,
                headers={
                    "Authorization": f"Bearer {config.sendgrid_api_key}",
                    "Content-Type": "application/json",
                },
            )
        return self._http

    async def close(self) -> None:
        if self._http and not self._http.is_closed:
            await self._http.aclose()

    async def send_email(
        self,
        to_email: str,
        to_name: str,
        subject: str,
        body: str,
        template_id: str | None = None,
        template_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send an email to a single recipient.

        When ``template_id`` is provided the ``body`` is ignored and the
        SendGrid Dynamic Template is used with ``template_data`` substitutions.

        Args:
            to_email: Recipient email address.
            to_name: Recipient display name.
            subject: Email subject line (ignored when using a template).
            body: Plain text + HTML fallback body.
            template_id: SendGrid Dynamic Template ID (optional).
            template_data: Key/value pairs for template substitution (optional).

        Returns:
            Dict with message_id and SendGrid status.
        """
        payload: dict[str, Any] = {
            "personalizations": [
                {
                    "to": [{"email": to_email, "name": to_name}],
                    "dynamic_template_data": template_data or {},
                }
            ],
            "from": {
                "email": config.sendgrid_from_email,
                "name": "Sales Team",
            },
        }

        if template_id:
            payload["template_id"] = template_id
        else:
            payload["subject"] = subject
            payload["content"] = [
                {"type": "text/plain", "value": body},
                {"type": "text/html", "value": body.replace("\n", "<br>")},
            ]

        http = await self._get_http()
        response = await http.post("/mail/send", json=payload)
        response.raise_for_status()

        # SendGrid returns 202 Accepted with an X-Message-Id header (no body)
        message_id = response.headers.get("X-Message-Id", "")
        logger.info(
            "Email sent to %s via SendGrid | message_id=%s template=%s",
            to_email,
            message_id,
            template_id or "none",
        )
        return {
            "message_id": message_id,
            "to_email": to_email,
            "template_id": template_id,
            "status_code": response.status_code,
        }


_sendgrid_client: SendGridClient | None = None


def get_sendgrid_client() -> SendGridClient:
    """Return the shared SendGridClient instance."""
    global _sendgrid_client
    if _sendgrid_client is None:
        _sendgrid_client = SendGridClient()
    return _sendgrid_client
