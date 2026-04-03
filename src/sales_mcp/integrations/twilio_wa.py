"""
integrations/twilio_wa.py — WhatsApp messaging client via Twilio.

Uses the Twilio Messages API (WhatsApp Business API channel).
All outbound messages are sent from the TWILIO_WHATSAPP_FROM number
(format: whatsapp:+1XXXXXXXXXX).

Supports plain text messages and media (image/PDF) attachments.
"""

import logging
from typing import Any
from urllib.parse import urlencode

import httpx

from sales_mcp.config import config

logger = logging.getLogger(__name__)

_TWILIO_API_BASE = "https://api.twilio.com/2010-04-01"


class TwilioWhatsAppClient:
    """Async client for sending WhatsApp messages via Twilio."""

    def __init__(self) -> None:
        self._http: httpx.AsyncClient | None = None

    async def _get_http(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(
                base_url=_TWILIO_API_BASE,
                timeout=config.http_timeout_seconds,
                auth=(config.twilio_account_sid, config.twilio_auth_token),
            )
        return self._http

    async def close(self) -> None:
        if self._http and not self._http.is_closed:
            await self._http.aclose()

    async def send_message(
        self,
        to_phone: str,
        message: str,
        media_url: str | None = None,
    ) -> dict[str, Any]:
        """Send a WhatsApp message to a phone number.

        Args:
            to_phone: Recipient phone number in E.164 format (+1XXXXXXXXXX).
            message: Text body of the WhatsApp message.
            media_url: Optional publicly accessible URL of an image or PDF
                       to attach to the message.

        Returns:
            Dict with Twilio message SID and delivery status.
        """
        # Twilio WhatsApp numbers must be prefixed with "whatsapp:"
        wa_to = to_phone if to_phone.startswith("whatsapp:") else f"whatsapp:{to_phone}"
        wa_from = config.twilio_whatsapp_from

        form_data: dict[str, str] = {
            "From": wa_from,
            "To": wa_to,
            "Body": message,
        }
        if media_url:
            form_data["MediaUrl"] = media_url

        http = await self._get_http()
        url = f"/Accounts/{config.twilio_account_sid}/Messages.json"
        response = await http.post(
            url,
            content=urlencode(form_data).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        response.raise_for_status()
        data = response.json()

        logger.info(
            "WhatsApp message sent to %s | sid=%s status=%s",
            to_phone,
            data.get("sid"),
            data.get("status"),
        )
        return {
            "sid": data.get("sid"),
            "status": data.get("status"),
            "to": data.get("to"),
            "from": data.get("from"),
            "date_created": data.get("date_created"),
            "error_code": data.get("error_code"),
            "error_message": data.get("error_message"),
        }


_twilio_wa_client: TwilioWhatsAppClient | None = None


def get_twilio_wa_client() -> TwilioWhatsAppClient:
    """Return the shared TwilioWhatsAppClient instance."""
    global _twilio_wa_client
    if _twilio_wa_client is None:
        _twilio_wa_client = TwilioWhatsAppClient()
    return _twilio_wa_client
