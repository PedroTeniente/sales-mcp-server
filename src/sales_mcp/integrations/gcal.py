"""
integrations/gcal.py — Google Calendar API client for scheduling discovery meetings.

Uses a Service Account with domain-wide delegation (no interactive OAuth).
The service account impersonates GCAL_SALES_REP_EMAIL to create events on their
calendar and invite prospects.

Every created event automatically includes a Google Meet conference link.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from sales_mcp.config import config

logger = logging.getLogger(__name__)

_SCOPES = ["https://www.googleapis.com/auth/calendar"]


class GoogleCalendarClient:
    """Sync-wrapped Google Calendar API client (the google client lib is sync)."""

    def __init__(self) -> None:
        self._service: Any = None

    def _get_service(self) -> Any:
        """Build and cache the Google Calendar API service."""
        if self._service is None:
            credentials = service_account.Credentials.from_service_account_file(
                config.gcal_service_account_path,
                scopes=_SCOPES,
            )
            # Impersonate the sales rep so events appear on their calendar
            delegated = credentials.with_subject(config.gcal_sales_rep_email)
            self._service = build("calendar", "v3", credentials=delegated, cache_discovery=False)
            logger.info(
                "Google Calendar service built (impersonating %s)", config.gcal_sales_rep_email
            )
        return self._service

    def get_available_slots(
        self,
        date_from: str,
        date_to: str,
        duration_minutes: int = 45,
    ) -> list[str]:
        """Return free time slots between date_from and date_to.

        Uses the FreeBusy API to find gaps in the sales rep's calendar.

        Args:
            date_from: ISO 8601 datetime string (e.g. "2024-03-01T09:00:00Z").
            date_to: ISO 8601 datetime string (e.g. "2024-03-05T18:00:00Z").
            duration_minutes: Required slot length in minutes.

        Returns:
            List of ISO 8601 start times for available slots.
        """
        service = self._get_service()
        body = {
            "timeMin": date_from,
            "timeMax": date_to,
            "items": [{"id": config.gcal_calendar_id}],
            "timeZone": "UTC",
        }
        freebusy = service.freebusy().query(body=body).execute()
        busy_periods: list[dict] = freebusy.get("calendars", {}).get(
            config.gcal_calendar_id, {}
        ).get("busy", [])

        logger.debug("FreeBusy returned %d busy periods", len(busy_periods))

        # Build candidate slots in working hours (09:00–18:00 UTC) every 30 min
        start_dt = datetime.fromisoformat(date_from.replace("Z", "+00:00"))
        end_dt = datetime.fromisoformat(date_to.replace("Z", "+00:00"))
        slot_delta = timedelta(minutes=30)
        duration_delta = timedelta(minutes=duration_minutes)

        busy_ranges = [
            (
                datetime.fromisoformat(b["start"].replace("Z", "+00:00")),
                datetime.fromisoformat(b["end"].replace("Z", "+00:00")),
            )
            for b in busy_periods
        ]

        available: list[str] = []
        cursor = start_dt
        while cursor + duration_delta <= end_dt:
            # Only consider working hours
            hour = cursor.hour
            if 9 <= hour <= 17:
                slot_end = cursor + duration_delta
                if not any(b_start < slot_end and b_end > cursor for b_start, b_end in busy_ranges):
                    available.append(cursor.isoformat())
            cursor += slot_delta

        logger.info(
            "get_available_slots found %d free slots between %s and %s",
            len(available),
            date_from,
            date_to,
        )
        return available

    def create_meeting(
        self,
        contact_email: str,
        contact_name: str,
        opportunity_name: str,
        start_time: str,
        duration_minutes: int = 45,
        meeting_type: str = "discovery",
        description: str = "",
    ) -> dict[str, Any]:
        """Create a Google Calendar event and return the Meet link.

        Args:
            contact_email: Prospect's email address — added as an attendee.
            contact_name: Prospect's display name (for the event title).
            opportunity_name: Salesforce Opportunity name (used in event title).
            start_time: ISO 8601 datetime string for the meeting start.
            duration_minutes: Meeting length in minutes.
            meeting_type: Meeting purpose label (e.g. 'discovery', 'demo').
            description: Optional meeting description / agenda.

        Returns:
            Dict with event_id, hangout_link, start, end, and html_link.
        """
        service = self._get_service()

        start_dt = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
        end_dt = start_dt + timedelta(minutes=duration_minutes)

        event_body: dict[str, Any] = {
            "summary": f"[{meeting_type.capitalize()}] {opportunity_name} — {contact_name}",
            "description": description or f"Sales {meeting_type} meeting with {contact_name}.",
            "start": {"dateTime": start_dt.isoformat(), "timeZone": "UTC"},
            "end": {"dateTime": end_dt.isoformat(), "timeZone": "UTC"},
            "attendees": [
                {"email": config.gcal_sales_rep_email, "responseStatus": "accepted"},
                {"email": contact_email},
            ],
            "conferenceData": {
                "createRequest": {
                    "requestId": f"sales-mcp-{start_dt.timestamp():.0f}",
                    "conferenceSolutionKey": {"type": "hangoutsMeet"},
                }
            },
            "reminders": {
                "useDefault": False,
                "overrides": [
                    {"method": "email", "minutes": 1440},  # 24h before
                    {"method": "popup", "minutes": 15},
                ],
            },
            "sendUpdates": "all",
        }

        try:
            event = (
                service.events()
                .insert(
                    calendarId=config.gcal_calendar_id,
                    body=event_body,
                    conferenceDataVersion=1,
                    sendUpdates="all",
                )
                .execute()
            )
        except HttpError as exc:
            logger.error("Google Calendar API error: %s", exc)
            raise

        hangout_link: str = event.get("hangoutLink", "")
        event_id: str = event.get("id", "")
        logger.info(
            "Meeting created | event_id=%s meet=%s start=%s",
            event_id,
            hangout_link,
            start_time,
        )
        return {
            "event_id": event_id,
            "hangout_link": hangout_link,
            "html_link": event.get("htmlLink", ""),
            "start": start_dt.isoformat(),
            "end": end_dt.isoformat(),
            "attendees": [a["email"] for a in event.get("attendees", [])],
        }


_gcal_client: GoogleCalendarClient | None = None


def get_gcal_client() -> GoogleCalendarClient:
    """Return the shared GoogleCalendarClient instance."""
    global _gcal_client
    if _gcal_client is None:
        _gcal_client = GoogleCalendarClient()
    return _gcal_client
