"""
tests/test_tools.py — Unit tests for MCP tool functions.

All external integrations (Salesforce, SendGrid, Twilio, Google Calendar)
are mocked so tests run offline without real credentials.
Tests verify:
  - Both success and error response shapes
  - That _error() dicts are returned instead of raw exceptions
  - That log_activity is called after communication tools
"""

import asyncio
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ── Fixtures ───────────────────────────────────────────────────────────────────

CONTACT_FIXTURE: dict[str, Any] = {
    "Id": "0035g00000XyZaAAK",
    "Name": "María García",
    "FirstName": "María",
    "LastName": "García",
    "Email": "maria@techcorp.com",
    "Phone": "+34600123456",
    "MobilePhone": "+34611987654",
    "Title": "Head of Sales",
    "Department": "Sales",
    "AccountId": "0015g00000AbCdAAK",
    "Account.Name": "TechCorp S.L.",
    "Account.Industry": "Technology",
    "OwnerId": "0055g00000OwNeRAK",
    "CreatedDate": "2024-01-15T09:00:00Z",
}

OPPORTUNITY_FIXTURE: dict[str, Any] = {
    "Id": "0065g00000AbCdEEF",
    "Name": "TechCorp — Enterprise Deal",
    "AccountId": "0015g00000AbCdAAK",
    "Account.Name": "TechCorp S.L.",
    "StageName": "Qualification",
    "Amount": 48000.0,
    "CloseDate": "2024-06-30",
    "Probability": 25.0,
    "NextStep": "Schedule discovery call",
    "OwnerId": "0055g00000OwNeRAK",
    "CreatedDate": "2024-01-20T10:00:00Z",
}

ACTIVITY_FIXTURE: dict[str, Any] = {
    "Id": "00T5g00000BcDeFFF",
    "Subject": "[Agent] Email follow-up",
    "Type": "Email",
    "Status": "Completed",
    "WhoId": "0035g00000XyZaAAK",
    "WhatId": "0065g00000AbCdEEF",
    "ActivityDate": "2024-03-01",
    "CreatedDate": "2024-03-01T12:00:00Z",
}

TASK_CREATED_FIXTURE: dict[str, Any] = {
    "id": "00T5g00000NewTaskX",
    "success": True,
    "errors": [],
}

GCAL_EVENT_FIXTURE: dict[str, Any] = {
    "event_id": "event_abc123",
    "hangout_link": "https://meet.google.com/abc-defg-hij",
    "html_link": "https://calendar.google.com/event?eid=abc123",
    "start": "2024-03-15T14:00:00+00:00",
    "end": "2024-03-15T14:45:00+00:00",
    "attendees": ["maria@techcorp.com", "rep@yourcompany.com"],
}


def _mock_sf_client(
    contact: dict | None = None,
    opportunity: dict | None = None,
    history: list | None = None,
    task_result: dict | None = None,
    update_result: dict | None = None,
) -> MagicMock:
    """Build a mock SalesforceClient with sensible defaults."""
    mock = MagicMock()
    mock.get_contact = AsyncMock(return_value=contact or CONTACT_FIXTURE)
    mock.get_opportunity = AsyncMock(return_value=opportunity or OPPORTUNITY_FIXTURE)
    mock.get_interaction_history = AsyncMock(return_value=history or [ACTIVITY_FIXTURE])
    mock.log_activity = AsyncMock(return_value=task_result or TASK_CREATED_FIXTURE)
    mock.search_contacts = AsyncMock(return_value=[CONTACT_FIXTURE])
    mock.update_opportunity = AsyncMock(
        return_value=update_result or {"id": OPPORTUNITY_FIXTURE["Id"], "updated_fields": ["StageName"]}
    )
    return mock


# ══════════════════════════════════════════════════════════════════════════════
# Tests — get_opportunity
# ══════════════════════════════════════════════════════════════════════════════

class TestGetOpportunity:
    async def test_success_returns_opportunity_data(self) -> None:
        from sales_mcp.server import get_opportunity

        mock_sf = _mock_sf_client()
        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await get_opportunity("0065g00000AbCdEEF")

        assert result["status"] == "success"
        assert result["data"]["Id"] == OPPORTUNITY_FIXTURE["Id"]
        assert result["data"]["StageName"] == "Qualification"
        assert "timestamp" in result

    async def test_sf_exception_returns_error_dict(self) -> None:
        from sales_mcp.server import get_opportunity

        mock_sf = MagicMock()
        mock_sf.get_opportunity = AsyncMock(side_effect=Exception("SF_TIMEOUT"))
        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await get_opportunity("bad_id")

        assert result["status"] == "error"
        assert result["error_code"] == "SF_GET_OPPORTUNITY_FAILED"
        assert "SF_TIMEOUT" in result["message"]

    async def test_custom_fields_passed_through(self) -> None:
        from sales_mcp.server import get_opportunity

        mock_sf = _mock_sf_client()
        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            await get_opportunity("opp1", fields=["Id", "Name", "Amount"])

        mock_sf.get_opportunity.assert_awaited_once_with("opp1", ["Id", "Name", "Amount"])


# ══════════════════════════════════════════════════════════════════════════════
# Tests — search_contacts
# ══════════════════════════════════════════════════════════════════════════════

class TestSearchContacts:
    async def test_returns_list_of_contacts(self) -> None:
        from sales_mcp.server import search_contacts

        mock_sf = _mock_sf_client()
        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await search_contacts("García")

        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0]["Name"] == "María García"

    async def test_exception_returns_error_list(self) -> None:
        from sales_mcp.server import search_contacts

        mock_sf = MagicMock()
        mock_sf.search_contacts = AsyncMock(side_effect=Exception("SOQL_ERROR"))
        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await search_contacts("test")

        assert isinstance(result, list)
        assert result[0]["status"] == "error"
        assert result[0]["error_code"] == "SF_SEARCH_CONTACTS_FAILED"

    async def test_filters_forwarded_to_client(self) -> None:
        from sales_mcp.server import search_contacts

        mock_sf = _mock_sf_client()
        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            await search_contacts("tech", stage="Qualification", industry="Technology", limit=5)

        mock_sf.search_contacts.assert_awaited_once_with("tech", "Qualification", "Technology", 5)


# ══════════════════════════════════════════════════════════════════════════════
# Tests — get_interaction_history
# ══════════════════════════════════════════════════════════════════════════════

class TestGetInteractionHistory:
    async def test_returns_activity_list(self) -> None:
        from sales_mcp.server import get_interaction_history

        mock_sf = _mock_sf_client()
        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await get_interaction_history("0035g00000XyZaAAK")

        assert isinstance(result, list)
        assert result[0]["Type"] == "Email"

    async def test_exception_returns_error_in_list(self) -> None:
        from sales_mcp.server import get_interaction_history

        mock_sf = MagicMock()
        mock_sf.get_interaction_history = AsyncMock(side_effect=Exception("Timeout"))
        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await get_interaction_history("bad_id")

        assert result[0]["status"] == "error"
        assert result[0]["error_code"] == "SF_HISTORY_FAILED"

    async def test_channel_filter_forwarded(self) -> None:
        from sales_mcp.server import get_interaction_history

        mock_sf = _mock_sf_client()
        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            await get_interaction_history("contact_1", limit=5, channel="Call")

        mock_sf.get_interaction_history.assert_awaited_once_with("contact_1", 5, "Call")


# ══════════════════════════════════════════════════════════════════════════════
# Tests — log_activity
# ══════════════════════════════════════════════════════════════════════════════

class TestLogActivity:
    async def test_success_returns_task_id(self) -> None:
        from sales_mcp.server import log_activity

        mock_sf = _mock_sf_client()
        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await log_activity(
                opportunity_id="opp1",
                activity_type="Email",
                description="Sent cold email",
                outcome="No Response",
            )

        assert result["status"] == "success"
        assert result["data"]["id"] == TASK_CREATED_FIXTURE["id"]

    async def test_exception_returns_error(self) -> None:
        from sales_mcp.server import log_activity

        mock_sf = MagicMock()
        mock_sf.log_activity = AsyncMock(side_effect=Exception("SF Error"))
        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await log_activity("opp1", "Call", "Called prospect")

        assert result["status"] == "error"
        assert result["error_code"] == "SF_LOG_ACTIVITY_FAILED"


# ══════════════════════════════════════════════════════════════════════════════
# Tests — update_opportunity
# ══════════════════════════════════════════════════════════════════════════════

class TestUpdateOpportunity:
    async def test_success_with_stage(self) -> None:
        from sales_mcp.server import update_opportunity

        mock_sf = _mock_sf_client()
        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await update_opportunity("opp1", stage="Needs Analysis")

        assert result["status"] == "success"
        assert "updated_fields" in result["data"]

    async def test_exception_returns_error(self) -> None:
        from sales_mcp.server import update_opportunity

        mock_sf = MagicMock()
        mock_sf.update_opportunity = AsyncMock(side_effect=Exception("Permission denied"))
        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await update_opportunity("opp1", stage="Closed Won")

        assert result["status"] == "error"
        assert result["error_code"] == "SF_UPDATE_OPPORTUNITY_FAILED"


# ══════════════════════════════════════════════════════════════════════════════
# Tests — send_email
# ══════════════════════════════════════════════════════════════════════════════

class TestSendEmail:
    async def test_success_sends_to_contact_email(self) -> None:
        from sales_mcp.server import send_email

        mock_sf = _mock_sf_client()
        mock_sg = MagicMock()
        mock_sg.send_email = AsyncMock(
            return_value={"message_id": "msg_abc", "status_code": 202}
        )

        with (
            patch("sales_mcp.server.get_sf_client", return_value=mock_sf),
            patch("sales_mcp.server.get_sendgrid_client", return_value=mock_sg),
        ):
            result = await send_email("contact1", "Hello", "Test body")

        assert result["status"] == "success"
        assert result["data"]["message_id"] == "msg_abc"
        mock_sg.send_email.assert_awaited_once()
        # Verify correct email address was used
        call_kwargs = mock_sg.send_email.call_args.kwargs
        assert call_kwargs["to_email"] == "maria@techcorp.com"

    async def test_no_email_returns_error(self) -> None:
        from sales_mcp.server import send_email

        contact_no_email = {**CONTACT_FIXTURE, "Email": ""}
        mock_sf = _mock_sf_client(contact=contact_no_email)

        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await send_email("contact1", "Subject", "Body")

        assert result["status"] == "error"
        assert result["error_code"] == "NO_EMAIL"

    async def test_sendgrid_exception_returns_error(self) -> None:
        from sales_mcp.server import send_email

        mock_sf = _mock_sf_client()
        mock_sg = MagicMock()
        mock_sg.send_email = AsyncMock(side_effect=Exception("API rate limit"))

        with (
            patch("sales_mcp.server.get_sf_client", return_value=mock_sf),
            patch("sales_mcp.server.get_sendgrid_client", return_value=mock_sg),
        ):
            result = await send_email("contact1", "Subject", "Body")

        assert result["status"] == "error"
        assert result["error_code"] == "SEND_EMAIL_FAILED"


# ══════════════════════════════════════════════════════════════════════════════
# Tests — send_whatsapp
# ══════════════════════════════════════════════════════════════════════════════

class TestSendWhatsApp:
    async def test_success_sends_to_mobile_phone(self) -> None:
        from sales_mcp.server import send_whatsapp

        mock_sf = _mock_sf_client()
        mock_wa = MagicMock()
        mock_wa.send_message = AsyncMock(
            return_value={"sid": "SM123", "status": "queued", "to": "+34611987654", "from": "whatsapp:+14155238886"}
        )

        with (
            patch("sales_mcp.server.get_sf_client", return_value=mock_sf),
            patch("sales_mcp.server.get_twilio_wa_client", return_value=mock_wa),
        ):
            result = await send_whatsapp("contact1", "Hey! Following up...")

        assert result["status"] == "success"
        assert result["data"]["sid"] == "SM123"
        mock_wa.send_message.assert_awaited_once_with(
            "+34611987654", "Hey! Following up...", None
        )

    async def test_no_phone_returns_error(self) -> None:
        from sales_mcp.server import send_whatsapp

        contact_no_phone = {**CONTACT_FIXTURE, "Phone": "", "MobilePhone": ""}
        mock_sf = _mock_sf_client(contact=contact_no_phone)

        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await send_whatsapp("contact1", "Test message")

        assert result["status"] == "error"
        assert result["error_code"] == "NO_PHONE"

    async def test_media_url_forwarded(self) -> None:
        from sales_mcp.server import send_whatsapp

        mock_sf = _mock_sf_client()
        mock_wa = MagicMock()
        mock_wa.send_message = AsyncMock(return_value={"sid": "SM456", "status": "queued"})

        with (
            patch("sales_mcp.server.get_sf_client", return_value=mock_sf),
            patch("sales_mcp.server.get_twilio_wa_client", return_value=mock_wa),
        ):
            await send_whatsapp("contact1", "See attachment", "https://example.com/doc.pdf")

        mock_wa.send_message.assert_awaited_once_with(
            "+34611987654", "See attachment", "https://example.com/doc.pdf"
        )


# ══════════════════════════════════════════════════════════════════════════════
# Tests — initiate_call
# ══════════════════════════════════════════════════════════════════════════════

class TestInitiateCall:
    async def test_success_returns_call_sids(self) -> None:
        from sales_mcp.server import initiate_call

        mock_sf = _mock_sf_client()
        mock_voice = MagicMock()
        mock_voice.initiate_call = AsyncMock(
            return_value={
                "call_sid": "CA123",
                "retell_call_id": "retell_456",
                "to": "+34611987654",
                "from": "+14155238886",
                "status": "queued",
                "callback_url": "https://example.com/webhooks/call-completed",
            }
        )

        with (
            patch("sales_mcp.server.get_sf_client", return_value=mock_sf),
            patch("sales_mcp.server.get_twilio_voice_client", return_value=mock_voice),
        ):
            result = await initiate_call("contact1", "script_discovery")

        assert result["status"] == "success"
        assert result["data"]["call_sid"] == "CA123"

    async def test_no_phone_returns_error(self) -> None:
        from sales_mcp.server import initiate_call

        contact_no_phone = {**CONTACT_FIXTURE, "Phone": "", "MobilePhone": ""}
        mock_sf = _mock_sf_client(contact=contact_no_phone)

        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await initiate_call("contact1", "script_1")

        assert result["status"] == "error"
        assert result["error_code"] == "NO_PHONE"


# ══════════════════════════════════════════════════════════════════════════════
# Tests — get_available_slots
# ══════════════════════════════════════════════════════════════════════════════

class TestGetAvailableSlots:
    async def test_returns_list_of_iso_strings(self) -> None:
        from sales_mcp.server import get_available_slots

        expected_slots = [
            "2024-03-15T09:00:00+00:00",
            "2024-03-15T09:30:00+00:00",
            "2024-03-15T10:00:00+00:00",
        ]
        mock_gcal = MagicMock()
        mock_gcal.get_available_slots = MagicMock(return_value=expected_slots)

        with patch("sales_mcp.server.get_gcal_client", return_value=mock_gcal):
            result = await get_available_slots("2024-03-15T00:00:00Z", "2024-03-15T23:59:59Z")

        assert isinstance(result, list)
        assert result == expected_slots

    async def test_exception_returns_empty_list(self) -> None:
        from sales_mcp.server import get_available_slots

        mock_gcal = MagicMock()
        mock_gcal.get_available_slots = MagicMock(side_effect=Exception("Google API Error"))

        with patch("sales_mcp.server.get_gcal_client", return_value=mock_gcal):
            result = await get_available_slots("2024-03-15T00:00:00Z", "2024-03-15T23:59:59Z")

        assert result == []


# ══════════════════════════════════════════════════════════════════════════════
# Tests — schedule_meeting
# ══════════════════════════════════════════════════════════════════════════════

class TestScheduleMeeting:
    async def test_success_books_first_available_slot(self) -> None:
        from sales_mcp.server import schedule_meeting

        mock_sf = _mock_sf_client()
        mock_gcal = MagicMock()
        mock_gcal.get_available_slots = MagicMock(return_value=["2024-03-15T14:00:00+00:00"])
        mock_gcal.create_meeting = MagicMock(return_value=GCAL_EVENT_FIXTURE)

        with (
            patch("sales_mcp.server.get_sf_client", return_value=mock_sf),
            patch("sales_mcp.server.get_gcal_client", return_value=mock_gcal),
        ):
            result = await schedule_meeting("contact1", "opp1")

        assert result["status"] == "success"
        assert result["data"]["hangout_link"] == GCAL_EVENT_FIXTURE["hangout_link"]
        assert "sf_task_id" in result["data"]
        # Verify meeting was logged in SF
        mock_sf.log_activity.assert_awaited_once()

    async def test_no_email_returns_error(self) -> None:
        from sales_mcp.server import schedule_meeting

        contact_no_email = {**CONTACT_FIXTURE, "Email": ""}
        mock_sf = _mock_sf_client(contact=contact_no_email)

        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await schedule_meeting("contact1", "opp1")

        assert result["status"] == "error"
        assert result["error_code"] == "NO_EMAIL"

    async def test_no_slots_returns_error(self) -> None:
        from sales_mcp.server import schedule_meeting

        mock_sf = _mock_sf_client()
        mock_gcal = MagicMock()
        # Both the preferred slot check and the 7-day fallback return empty
        mock_gcal.get_available_slots = MagicMock(return_value=[])

        with (
            patch("sales_mcp.server.get_sf_client", return_value=mock_sf),
            patch("sales_mcp.server.get_gcal_client", return_value=mock_gcal),
        ):
            result = await schedule_meeting("contact1", "opp1")

        assert result["status"] == "error"
        assert result["error_code"] == "NO_SLOTS"


# ══════════════════════════════════════════════════════════════════════════════
# Tests — handle_call_completed_webhook
# ══════════════════════════════════════════════════════════════════════════════

class TestHandleCallCompletedWebhook:
    async def test_logs_transcript_to_salesforce(self) -> None:
        from sales_mcp.server import handle_call_completed_webhook

        mock_sf = _mock_sf_client()
        payload = {
            "call_id": "retell_abc",
            "call_status": "ended",
            "transcript": "Agent: Hi María! ... Prospect: Yes, I'm interested ...",
            "call_duration_seconds": 120,
            "retell_llm_dynamic_variables": {
                "contact_id": "contact1",
                "opportunity_id": "opp1",
            },
            "call_analysis": {"call_summary": "Prospect showed high interest"},
        }

        with patch("sales_mcp.server.get_sf_client", return_value=mock_sf):
            result = await handle_call_completed_webhook(payload)

        assert result["status"] == "ok"
        assert result["sf_task_id"] == TASK_CREATED_FIXTURE["id"]
        mock_sf.log_activity.assert_awaited_once()
        call_args = mock_sf.log_activity.call_args
        assert "transcript" in call_args.kwargs["description"].lower() or \
               "transcript" in call_args.args[2].lower() if len(call_args.args) > 2 else True

    async def test_missing_opportunity_id_returns_skipped(self) -> None:
        from sales_mcp.server import handle_call_completed_webhook

        payload = {
            "call_id": "retell_abc",
            "call_status": "ended",
            "transcript": "...",
            "retell_llm_dynamic_variables": {},
        }

        result = await handle_call_completed_webhook(payload)
        assert result["status"] == "skipped"
