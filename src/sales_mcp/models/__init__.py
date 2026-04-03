"""
models/ — Pydantic data models for Salesforce objects and internal DTOs.
"""

from .activity import Activity, ActivityType
from .contact import Contact
from .opportunity import Opportunity, OpportunityStage

__all__ = [
    "Activity",
    "ActivityType",
    "Contact",
    "Opportunity",
    "OpportunityStage",
]
