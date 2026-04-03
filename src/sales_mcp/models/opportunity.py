"""
models/opportunity.py — Pydantic model for Salesforce Opportunity objects.

Represents the subset of Opportunity fields used by sales follow-up agents.
All fields are optional so the model can represent partial payloads returned
from SOQL SELECT clauses that request only specific fields.
"""

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class OpportunityStage(StrEnum):
    """Standard Salesforce opportunity stage names."""

    PROSPECTING = "Prospecting"
    QUALIFICATION = "Qualification"
    NEEDS_ANALYSIS = "Needs Analysis"
    VALUE_PROPOSITION = "Value Proposition"
    PERCEPTION_ANALYSIS = "Id. Decision Makers"
    PROPOSAL = "Proposal/Price Quote"
    NEGOTIATION = "Negotiation/Review"
    CLOSED_WON = "Closed Won"
    CLOSED_LOST = "Closed Lost"


class Opportunity(BaseModel):
    """Salesforce Opportunity record."""

    id: str | None = Field(None, alias="Id")
    name: str | None = Field(None, alias="Name")
    account_id: str | None = Field(None, alias="AccountId")
    account_name: str | None = Field(None, alias="Account.Name")
    stage_name: str | None = Field(None, alias="StageName")
    amount: float | None = Field(None, alias="Amount")
    close_date: date | None = Field(None, alias="CloseDate")
    probability: float | None = Field(None, alias="Probability")
    next_step: str | None = Field(None, alias="NextStep")
    description: str | None = Field(None, alias="Description")
    lead_source: str | None = Field(None, alias="LeadSource")
    owner_id: str | None = Field(None, alias="OwnerId")
    created_date: datetime | None = Field(None, alias="CreatedDate")
    last_modified_date: datetime | None = Field(None, alias="LastModifiedDate")

    # Custom fields (common in SF orgs)
    extra: dict[str, Any] = Field(default_factory=dict)

    model_config = {"populate_by_name": True}

    def to_agent_dict(self) -> dict[str, Any]:
        """Return a clean dict for agent consumption (camelCase keys stripped)."""
        return self.model_dump(exclude_none=True, by_alias=False)
