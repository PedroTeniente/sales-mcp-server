"""
tests/test_integrations.py — Integration-level tests for external service clients.

Tests verify:
  - Correct construction of SOQL queries (no injection vulnerabilities)
  - Correct HTTP payload shapes sent to external APIs
  - Token refresh logic in the Salesforce client
  - Error handling in each integration client

Uses respx to intercept httpx calls without making real HTTP requests.
Google Calendar (sync client) is mocked with MagicMock.
"""

import json
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import respx


# ── Helpers ────────────────────────────────────────────────────────────────────

def _make_sf_client() -> "SalesforceClient":  # type: ignore[name-defined]
    """Return a fresh SalesforceClient with a pre-set (unexpired) access token."""
    from sales_mcp.integrations.salesforce import SalesforceClient

    client = SalesforceClient()
    client._access_token = "fake_token_123"
    client._token_expiry = time.time() + 3600
    return client


# ══════════════════════════════════════════════════════════════════════════════
# Salesforce — SOQL query construction
# ══════════════════════════════════════════════════════════════════════════════

class TestSalesforceSOQL:
    """Verify that SOQL queries are constructed correctly and safely."""

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_contacts_basic_soql(self) -> None:
        """Basic search produces a valid SOQL SELECT with WHERE clause."""
        from sales_mcp.config import config

        # Mock the SOQL query endpoint
        route = respx.get(f"{config.sf_base_url}/query").mock(
            return_value=httpx.Response(
                200,
                json={"totalSize": 1, "done": True, "records": [{"Id": "003x", "Name": "Test"}]},
            )
        )

        client = _make_sf_client()
        result = await client.search_contacts("García")

        assert route.called
        soql: str = route.calls[0].request.url.params["q"]
        assert "FROM Contact" in soql
        assert "García" in soql
        assert "LIMIT" in soql

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_contacts_single_quote_escaped(self) -> None:
        """Single quotes in search terms are escaped to prevent SOQL injection."""
        from sales_mcp.config import config

        route = respx.get(f"{config.sf_base_url}/query").mock(
            return_value=httpx.Response(200, json={"records": []})
        )

        client = _make_sf_client()
        await client.search_contacts("O'Brien")

        soql: str = route.calls[0].request.url.params["q"]
        # Must be escaped to prevent SOQL injection
        assert "O\\'Brien" in soql or "O''Brien" in soql

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_contacts_with_industry_filter(self) -> None:
        """Industry filter adds AND clause to the SOQL WHERE."""
        from sales_mcp.config import config

        route = respx.get(f"{config.sf_base_url}/query").mock(
            return_value=httpx.Response(200, json={"records": []})
        )

        client = _make_sf_client()
        await client.search_contacts("test", industry="Healthcare")

        soql: str = route.calls[0].request.url.params["q"]
        assert "Account.Industry" in soql
        assert "Healthcare" in soql

    @respx.mock
    @pytest.mark.asyncio
    async def test_search_contacts_with_stage_filter(self) -> None:
        """Stage filter adds OpportunityContactRole subquery to SOQL."""
        from sales_mcp.config import config

        route = respx.get(f"{config.sf_base_url}/query").mock(
            return_value=httpx.Response(200, json={"records": []})
        )

        client = _make_sf_client()
        await client.search_contacts("test", stage="Qualification")

        soql: str = route.calls[0].request.url.params["q"]
        assert "OpportunityContactRole" in soql
        assert "Qualification" in soql

    @respx.mock
    @pytest.mark.asyncio
    async def test_get_interaction_history_soql_structure(self) -> None:
        """History query selects from Task with WhoId filter and ORDER BY."""
        from sales_mcp.config import config

        route = respx.get(f"{config.sf_base_url}/query").mock(
            return_value=httpx.Response(200, json={"records": []})
        )

        client = _make_sf_client()
        await client.get_interaction_history("contact123", limit=5)

        soql: str = route.calls[0].request.url.params["q"]
        assert "FROM Task" in soql
        assert "WhoId = 'contact123'" in soql
        assert "ORDER BY ActivityDate DESC" in soql
        assert "LIMIT 5" in soql

    @respx.mock
    @pytest.mark.asyncio
    async def test_get_interaction_history_channel_filter(self) -> None:
        """Channel filter adds AND Type = ... clause."""
        from sales_mcp.config import config

        route = respx.get(f"{config.sf_base_url}/query").mock(
            return_value=httpx.Response(200, json={"records": []})
        )

        client = _make_sf_client()
        await client.get_interaction_history("contact123", channel="Call")

        soql: str = route.calls[0].request.url.params["q"]
        assert "Type = 'Call'" in soql


# ══════════════════════════════════════════════════════════════════════════════
# Salesforce — Token management
# ══════════════════════════════════════════════════════════════════════════════

class TestSalesforceTokenManagement:
    @respx.mock
    @pytest.mark.asyncio
    async def test_token_refreshed_when_expired(self) -> None:
        """Client automatically refreshes token when it's past expiry."""
        from sales_mcp.config import config
        from sales_mcp.integrations.salesforce import SalesforceClient

        # Mock the token endpoint
        respx.post(f"{config.sf_instance_url}/services/oauth2/token").mock(
            return_value=httpx.Response(200, json={"access_token": "new_token_xyz"})
        )
        # Mock the SOQL endpoint
        respx.get(f"{config.sf_base_url}/query").mock(
            return_value=httpx.Response(200, json={"records": []})
        )

        client = SalesforceClient()
        client._access_token = "old_expired_token"
        client._token_expiry = time.time() - 1  # already expired

        with patch.object(client, "_build_jwt_assertion", return_value="fake_assertion"):
            await client.search_contacts("test")

        assert client._access_token == "new_token_xyz"

    @pytest.mark.asyncio
    async def test_token_not_refreshed_when_valid(self) -> None:
        """Client skips token refresh when token is still valid."""
        from sales_mcp.integrations.salesforce import SalesforceClient

        client = SalesforceClient()
        client._access_token = "still_valid_token"
        client._token_expiry = time.time() + 3600

        with patch.object(client, "_refresh_token", new_callable=AsyncMock) as mock_refresh:
            await client._ensure_token()

        mock_refresh.assert_not_awaited()


# ══════════════════════════════════════════════════════════════════════════════
# Salesforce — log_activity payload
# ══════════════════════════════════════════════════════════════════════════════

class TestSalesforceLogActivity:
    @respx.mock
    @pytest.mark.asyncio
    async def test_log_activity_posts_correct_payload(self) -> None:
        from sales_mcp.config import config

        route = respx.post(f"{config.sf_base_url}/sobjects/Task").mock(
            return_value=httpx.Response(201, json={"id": "00Txxx", "success": True, "errors": []})
        )

        client = _make_sf_client()
        await client.log_activity(
            opportunity_id="opp1",
            activity_type="WhatsApp",
            description="Sent intro message",
            outcome="Interested",
            contact_id="contact1",
        )

        assert route.called
        body = json.loads(route.calls[0].request.content)
        assert body["WhatId"] == "opp1"
        assert body["Type"] == "WhatsApp"
        assert body["Status"] == "Completed"
        assert body["Description"] == "Sent intro message"
        assert body["CallResult"] == "Interested"
        assert body["WhoId"] == "contact1"

    @respx.mock
    @pytest.mark.asyncio
    async def test_log_activity_without_optional_fields(self) -> None:
        from sales_mcp.config import config

        route = respx.post(f"{config.sf_base_url}/sobjects/Task").mock(
            return_value=httpx.Response(201, json={"id": "00Tyyy", "success": True, "errors": []})
        )

        client = _make_sf_client()
        await client.log_activity(
            opportunity_id="opp2",
            activity_type="Email",
            description="Sent cold email",
        )

        body = json.loads(route.calls[0].request.content)
        assert "CallResult" not in body
        assert "WhoId" not in body


# ══════════════════════════════════════════════════════════════════════════════
# Salesforce — update_opportunity payload
# ══════════════════════════════════════════════════════════════════════════════

class TestSalesforceUpdateOpportunity:
    @respx.mock
    @pytest.mark.asyncio
    async def test_update_opportunity_patches_correct_fields(self) -> None:
        from sales_mcp.config import config

        route = respx.patch(f"{config.sf_base_url}/sobjects/Opportunity/opp123").mock(
            return_value=httpx.Response(204)  # SF returns 204 No Content on PATCH
        )

        client = _make_sf_client()
        result = await client.update_opportunity(
            "opp123",
            stage="Needs Analysis",
            next_step="Send proposal",
            extra_fields={"Amount": 75000},
        )

        assert route.called
        body = json.loads(route.calls[0].request.content)
        assert body["StageName"] == "Needs Analysis"
        assert body["NextStep"] == "Send proposal"
        assert body["Amount"] == 75000
        assert result["id"] == "opp123"
        assert set(result["updated_fields"]) >= {"StageName", "NextStep", "Amount"}

    @pytest.mark.asyncio
    async def test_update_opportunity_noop_when_no_fields(self) -> None:
        client = _make_sf_client()
        result = await client.update_opportunity("opp123")
        assert result["status"] == "noop"


# ══════════════════════════════════════════════════════════════════════════════
# SendGrid — email payload
# ══════════════════════════════════════════════════════════════════════════════

class TestSendGridClient:
    @respx.mock
    @pytest.mark.asyncio
    async def test_send_email_plain_text_payload(self) -> None:
        from sales_mcp.integrations.sendgrid import SendGridClient

        route = respx.post("https://api.sendgrid.com/v3/mail/send").mock(
            return_value=httpx.Response(
                202, headers={"X-Message-Id": "msg_test_123"}
            )
        )

        client = SendGridClient()
        result = await client.send_email(
            to_email="prospect@test.com",
            to_name="Test User",
            subject="Hello!",
            body="This is a test email.",
        )

        assert result["message_id"] == "msg_test_123"
        assert result["status_code"] == 202

        body = json.loads(route.calls[0].request.content)
        assert body["personalizations"][0]["to"][0]["email"] == "prospect@test.com"
        assert body["subject"] == "Hello!"
        assert "template_id" not in body

    @respx.mock
    @pytest.mark.asyncio
    async def test_send_email_with_template_omits_subject(self) -> None:
        from sales_mcp.integrations.sendgrid import SendGridClient

        route = respx.post("https://api.sendgrid.com/v3/mail/send").mock(
            return_value=httpx.Response(202, headers={"X-Message-Id": "msg_tmpl"})
        )

        client = SendGridClient()
        await client.send_email(
            to_email="prospect@test.com",
            to_name="Test User",
            subject="Ignored",
            body="Ignored",
            template_id="d-abc123",
            template_data={"first_name": "Test"},
        )

        body = json.loads(route.calls[0].request.content)
        assert body["template_id"] == "d-abc123"
        assert "subject" not in body
        assert "content" not in body
        assert body["personalizations"][0]["dynamic_template_data"]["first_name"] == "Test"


# ══════════════════════════════════════════════════════════════════════════════
# Twilio WhatsApp — message payload
# ══════════════════════════════════════════════════════════════════════════════

class TestTwilioWhatsAppClient:
    @respx.mock
    @pytest.mark.asyncio
    async def test_send_message_correct_payload(self) -> None:
        from sales_mcp.config import config
        from sales_mcp.integrations.twilio_wa import TwilioWhatsAppClient

        url = (
            f"https://api.twilio.com/2010-04-01"
            f"/Accounts/{config.twilio_account_sid}/Messages.json"
        )
        route = respx.post(url).mock(
            return_value=httpx.Response(
                201,
                json={
                    "sid": "SM_test_abc",
                    "status": "queued",
                    "to": "whatsapp:+34611987654",
                    "from": config.twilio_whatsapp_from,
                    "date_created": "2024-03-01T10:00:00Z",
                    "error_code": None,
                    "error_message": None,
                },
            )
        )

        client = TwilioWhatsAppClient()
        result = await client.send_message("+34611987654", "Hello prospect!")

        assert route.called
        assert result["sid"] == "SM_test_abc"
        assert result["status"] == "queued"

        # Verify payload has whatsapp: prefix
        content = route.calls[0].request.content.decode()
        assert "whatsapp%3A%2B34611987654" in content or "whatsapp:+34611987654" in content

    @respx.mock
    @pytest.mark.asyncio
    async def test_send_message_with_media_url(self) -> None:
        from sales_mcp.config import config
        from sales_mcp.integrations.twilio_wa import TwilioWhatsAppClient

        url = (
            f"https://api.twilio.com/2010-04-01"
            f"/Accounts/{config.twilio_account_sid}/Messages.json"
        )
        route = respx.post(url).mock(
            return_value=httpx.Response(
                201,
                json={"sid": "SM_media", "status": "queued"},
            )
        )

        client = TwilioWhatsAppClient()
        await client.send_message("+34611987654", "See attached", "https://example.com/file.pdf")

        content = route.calls[0].request.content.decode()
        assert "MediaUrl" in content


# ══════════════════════════════════════════════════════════════════════════════
# Google Calendar — FreeBusy and event creation
# ══════════════════════════════════════════════════════════════════════════════

class TestGoogleCalendarClient:
    def test_get_available_slots_excludes_busy_periods(self) -> None:
        """Available slots calculation correctly excludes busy calendar blocks."""
        from sales_mcp.integrations.gcal import GoogleCalendarClient

        client = GoogleCalendarClient()

        # Mock the Google service
        mock_service = MagicMock()
        mock_freebusy = {
            "calendars": {
                "cal@example.com": {
                    "busy": [
                        {
                            "start": "2024-03-15T09:00:00Z",
                            "end": "2024-03-15T10:30:00Z",
                        }
                    ]
                }
            }
        }
        mock_service.freebusy().query().execute.return_value = mock_freebusy

        with (
            patch.object(client, "_get_service", return_value=mock_service),
            patch("sales_mcp.integrations.gcal.config") as mock_config,
        ):
            mock_config.gcal_calendar_id = "cal@example.com"
            slots = client.get_available_slots(
                "2024-03-15T08:00:00Z",
                "2024-03-15T12:00:00Z",
                duration_minutes=45,
            )

        # 09:00–10:30 is busy; slots starting at 09:00, 09:30 and partially 10:00 should be gone
        slot_hours = [s[11:16] for s in slots]  # extract HH:MM
        assert "09:00" not in slot_hours
        assert "09:30" not in slot_hours

    def test_create_meeting_event_body(self) -> None:
        """create_meeting builds an event body with Meet link and correct times."""
        from sales_mcp.integrations.gcal import GoogleCalendarClient

        client = GoogleCalendarClient()

        mock_event_response = {
            "id": "evt_123",
            "hangoutLink": "https://meet.google.com/abc-xyz",
            "htmlLink": "https://calendar.google.com/event?eid=abc",
            "attendees": [
                {"email": "prospect@test.com"},
                {"email": "rep@company.com"},
            ],
        }

        mock_service = MagicMock()
        mock_service.events().insert().execute.return_value = mock_event_response

        with (
            patch.object(client, "_get_service", return_value=mock_service),
            patch("sales_mcp.integrations.gcal.config") as mock_config,
        ):
            mock_config.gcal_calendar_id = "rep@company.com"
            mock_config.gcal_sales_rep_email = "rep@company.com"

            result = client.create_meeting(
                contact_email="prospect@test.com",
                contact_name="Test Prospect",
                opportunity_name="Big Deal",
                start_time="2024-03-15T14:00:00Z",
                duration_minutes=45,
                meeting_type="discovery",
            )

        assert result["event_id"] == "evt_123"
        assert result["hangout_link"] == "https://meet.google.com/abc-xyz"
        assert "prospect@test.com" in result["attendees"]

        # Verify insert was called with conferenceDataVersion=1 for Meet link
        insert_call_kwargs = mock_service.events().insert.call_args.kwargs
        assert insert_call_kwargs.get("conferenceDataVersion") == 1
