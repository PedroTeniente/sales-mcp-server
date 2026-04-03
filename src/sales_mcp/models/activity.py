"""
models/activity.py — Pydantic models for Salesforce Activity records (Task / Event).

Activities represent logged interactions with contacts: calls, emails, WhatsApp
messages, meetings, and notes. They are linked to both a Contact (WhoId) and an
Opportunity (WhatId) in Salesforce.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class ActivityType(StrEnum):
    """Canonical activity types used by the sales follow-up agents."""

    EMAIL = "Email"
    WHATSAPP = "WhatsApp"
    CALL = "Call"
    MEETING = "Meeting"
    NOTE = "Note"
    DEMO = "Demo"
    FOLLOW_UP = "Follow-Up"


class Activity(BaseModel):
    """Salesforce Task or Event record (unified view for agents)."""

    id: str | None = Field(None, alias="Id")
    subject: str | None = Field(None, alias="Subject")
    activity_type: str | None = Field(None, alias="Type")
    status: str | None = Field(None, alias="Status")
    priority: str | None = Field(None, alias="Priority")
    description: str | None = Field(None, alias="Description")
    outcome: str | None = Field(None, alias="CallResult")  # custom / standard field

    # Relations
    who_id: str | None = Field(None, alias="WhoId")    # Contact or Lead
    what_id: str | None = Field(None, alias="WhatId")  # Opportunity / Account

    # Timing
    activity_date: datetime | None = Field(None, alias="ActivityDate")
    created_date: datetime | None = Field(None, alias="CreatedDate")
    last_modified_date: datetime | None = Field(None, alias="LastModifiedDate")

    # Channel-specific extras (stored in Description or custom fields)
    channel: str | None = None  # filled in by integrations layer
    transcript: str | None = None

    model_config = {"populate_by_name": True}

    def to_agent_dict(self) -> dict[str, Any]:
        """Return a clean dict for agent consumption."""
        return self.model_dump(exclude_none=True, by_alias=False)
