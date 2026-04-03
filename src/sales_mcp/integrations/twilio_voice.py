"""
integrations/twilio_voice.py — Outbound voice call client via Twilio + Retell AI.

Flow:
1. Twilio Programmable Voice initiates an outbound call to the prospect.
2. The call connects to Retell AI via the TwiML <Connect><Stream> verb,
   handing off STT/TTS to the configured Retell agent.
3. When the call ends, Retell AI POSTs a webhook to
   {WEBHOOK_BASE_URL}/webhooks/call-completed containing the transcript,
   duration, and outcome.
4. The webhook handler (in server.py) calls log_activity() to persist the
   transcript and outcome in Salesforce.

This module is responsible for steps 1-2 only.
"""

import logging
from typing import Any
from urllib.parse import urlencode

import httpx

from sales_mcp.config import config

logger = logging.getLogger(__name__)

_TWILIO_API_BASE = "https://api.twilio.com/2010-04-01"
_RETELL_API_BASE = "https://api.retellai.com/v2"


class TwilioVoiceClient:
    """Async client for initiating outbound calls via Twilio + Retell AI."""

    def __init__(self) -> None:
        self._twilio_http: httpx.AsyncClient | None = None
        self._retell_http: httpx.AsyncClient | None = None

    async def _get_twilio_http(self) -> httpx.AsyncClient:
        if self._twilio_http is None or self._twilio_http.is_closed:
            self._twilio_http = httpx.AsyncClient(
                base_url=_TWILIO_API_BASE,
                timeout=config.http_timeout_seconds,
                auth=(config.twilio_account_sid, config.twilio_auth_token),
            )
        return self._twilio_http

    async def _get_retell_http(self) -> httpx.AsyncClient:
        if self._retell_http is None or self._retell_http.is_closed:
            self._retell_http = httpx.AsyncClient(
                base_url=_RETELL_API_BASE,
                timeout=config.http_timeout_seconds,
                headers={
                    "Authorization": f"Bearer {config.retell_api_key}",
                    "Content-Type": "application/json",
                },
            )
        return self._retell_http

    async def close(self) -> None:
        for client in (self._twilio_http, self._retell_http):
            if client and not client.is_closed:
                await client.aclose()

    def _build_twiml(self, retell_ws_url: str) -> str:
        """Build TwiML that connects Twilio to Retell AI via WebSocket stream."""
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<Response>"
            "<Connect>"
            f'<Stream url="{retell_ws_url}" />'
            "</Connect>"
            "</Response>"
        )

    async def initiate_call(
        self,
        to_phone: str,
        script_id: str,
        callback_url: str | None = None,
        contact_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Initiate an outbound AI voice call.

        1. Creates a Retell call via the Retell API to get a WebSocket URL.
        2. Uses that URL in a TwiML response passed to Twilio to connect
           the prospect's phone to the Retell AI agent.

        Args:
            to_phone: Prospect phone in E.164 format (+1XXXXXXXXXX).
            script_id: Retell agent script / persona ID (maps to retell_agent_id
                       by default; pass a custom one for script overrides).
            callback_url: Override for the Retell AI post-call webhook URL.
                          Defaults to config.call_completed_webhook_url.
            contact_metadata: Optional dict passed to Retell as agent metadata
                              so the AI agent can personalise the conversation.

        Returns:
            Dict with Twilio call SID, Retell call ID, and status.
        """
        effective_callback = callback_url or config.call_completed_webhook_url
        agent_id = script_id or config.retell_agent_id

        # Step 1: Register the call with Retell AI
        retell_http = await self._get_retell_http()
        retell_payload: dict[str, Any] = {
            "agent_id": agent_id,
            "from_number": config.twilio_voice_from,
            "to_number": to_phone,
            "metadata": contact_metadata or {},
            "retell_llm_dynamic_variables": contact_metadata or {},
        }
        retell_response = await retell_http.post("/create-phone-call", json=retell_payload)
        retell_response.raise_for_status()
        retell_data = retell_response.json()
        retell_call_id: str = retell_data.get("call_id", "")
        retell_ws_url: str = retell_data.get("access_token", "")

        logger.info(
            "Retell call registered | call_id=%s agent_id=%s to=%s",
            retell_call_id,
            agent_id,
            to_phone,
        )

        # Step 2: Initiate the outbound Twilio call using TwiML to connect to Retell
        twiml_url = f"{config.webhook_base_url}/twiml/connect-retell?call_id={retell_call_id}"

        twilio_http = await self._get_twilio_http()
        form_data: dict[str, str] = {
            "To": to_phone,
            "From": config.twilio_voice_from,
            "Url": twiml_url,
            "StatusCallback": effective_callback,
            "StatusCallbackEvent": "completed",
            "StatusCallbackMethod": "POST",
        }
        twilio_response = await twilio_http.post(
            f"/Accounts/{config.twilio_account_sid}/Calls.json",
            content=urlencode(form_data).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        twilio_response.raise_for_status()
        twilio_data = twilio_response.json()

        call_sid: str = twilio_data.get("sid", "")
        logger.info(
            "Twilio call initiated | sid=%s to=%s retell_call_id=%s",
            call_sid,
            to_phone,
            retell_call_id,
        )

        return {
            "call_sid": call_sid,
            "retell_call_id": retell_call_id,
            "to": to_phone,
            "from": config.twilio_voice_from,
            "status": twilio_data.get("status"),
            "callback_url": effective_callback,
        }


_twilio_voice_client: TwilioVoiceClient | None = None


def get_twilio_voice_client() -> TwilioVoiceClient:
    """Return the shared TwilioVoiceClient instance."""
    global _twilio_voice_client
    if _twilio_voice_client is None:
        _twilio_voice_client = TwilioVoiceClient()
    return _twilio_voice_client
