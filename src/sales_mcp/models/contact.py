"""
models/contact.py — Pydantic model for Salesforce Contact objects.

Covers the fields relevant to sales outreach: identity, contact channels,
account association, and communication preferences.
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, EmailStr, Field


class Contact(BaseModel):
    """Salesforce Contact record."""

    id: str | None = Field(None, alias="Id")
    first_name: str | None = Field(None, alias="FirstName")
    last_name: str | None = Field(None, alias="LastName")
    name: str | None = Field(None, alias="Name")
    email: EmailStr | None = Field(None, alias="Email")
    phone: str | None = Field(None, alias="Phone")
    mobile_phone: str | None = Field(None, alias="MobilePhone")
    title: str | None = Field(None, alias="Title")
    department: str | None = Field(None, alias="Department")
    account_id: str | None = Field(None, alias="AccountId")
    account_name: str | None = Field(None, alias="Account.Name")
    industry: str | None = Field(None, alias="Account.Industry")
    owner_id: str | None = Field(None, alias="OwnerId")
    lead_source: str | None = Field(None, alias="LeadSource")
    description: str | None = Field(None, alias="Description")
    created_date: datetime | None = Field(None, alias="CreatedDate")
    last_modified_date: datetime | None = Field(None, alias="LastModifiedDate")

    # Preferred communication channel (custom field common in sales orgs)
    preferred_channel: str | None = Field(None, alias="Preferred_Channel__c")

    model_config = {"populate_by_name": True}

    @property
    def display_name(self) -> str:
        return self.name or f"{self.first_name or ''} {self.last_name or ''}".strip()

    @property
    def best_phone(self) -> str | None:
        """Return mobile phone if available, otherwise main phone."""
        return self.mobile_phone or self.phone

    def to_agent_dict(self) -> dict[str, Any]:
        """Return a clean dict for agent consumption."""
        return self.model_dump(exclude_none=True, by_alias=False)
