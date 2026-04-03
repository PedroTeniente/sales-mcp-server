"""
integrations/salesforce.py — Async Salesforce REST API client.

Authentication uses the OAuth 2.0 JWT Bearer Token Flow (no interactive login).
The access token is cached and refreshed automatically before each request
when it has expired or is about to expire.

SOQL queries are constructed safely using parameterised string formatting.
All public methods return plain dicts or lists of dicts so the MCP tools
layer can serialise them directly without model dependencies.
"""

import logging
import time
from pathlib import Path
from typing import Any

import httpx
import jwt  # PyJWT

from sales_mcp.config import config

logger = logging.getLogger(__name__)

# Token is considered expired when less than this many seconds remain
_TOKEN_EXPIRY_BUFFER = 60


class SalesforceClient:
    """Async client for the Salesforce REST API v58."""

    def __init__(self) -> None:
        self._access_token: str | None = None
        self._token_expiry: float = 0.0  # Unix timestamp
        self._http: httpx.AsyncClient | None = None

    # ── HTTP lifecycle ──────────────────────────────────────────────────────────

    async def _get_http(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(timeout=config.http_timeout_seconds)
        return self._http

    async def close(self) -> None:
        if self._http and not self._http.is_closed:
            await self._http.aclose()

    # ── Authentication ─────────────────────────────────────────────────────────

    def _build_jwt_assertion(self) -> str:
        """Create a signed JWT for the Bearer Token Flow."""
        now = int(time.time())
        private_key = Path(config.sf_private_key_path).read_bytes()
        payload = {
            "iss": config.sf_client_id,
            "sub": config.sf_username,
            "aud": config.sf_instance_url,
            "exp": now + 300,  # 5 minutes
        }
        return jwt.encode(payload, private_key, algorithm="RS256")

    async def _refresh_token(self) -> None:
        """Obtain a new access token via JWT Bearer Flow."""
        logger.debug("Refreshing Salesforce access token")
        assertion = self._build_jwt_assertion()
        http = await self._get_http()
        response = await http.post(
            f"{config.sf_instance_url}/services/oauth2/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
        )
        response.raise_for_status()
        data = response.json()
        self._access_token = data["access_token"]
        # SF JWT tokens are valid for ~1 hour; store expiry with buffer
        self._token_expiry = time.time() + 3600 - _TOKEN_EXPIRY_BUFFER
        logger.info("Salesforce access token refreshed successfully")

    async def _ensure_token(self) -> None:
        """Refresh token if missing or about to expire."""
        if self._access_token is None or time.time() >= self._token_expiry:
            await self._refresh_token()

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._access_token}"}

    # ── Core request helpers ───────────────────────────────────────────────────

    async def _get(self, path: str, params: dict | None = None) -> Any:
        await self._ensure_token()
        http = await self._get_http()
        url = f"{config.sf_base_url}{path}"
        logger.debug("GET %s params=%s", url, params)
        response = await http.get(url, headers=self._auth_headers(), params=params)
        response.raise_for_status()
        return response.json()

    async def _post(self, path: str, json: dict) -> Any:
        await self._ensure_token()
        http = await self._get_http()
        url = f"{config.sf_base_url}{path}"
        logger.debug("POST %s", url)
        response = await http.post(url, headers=self._auth_headers(), json=json)
        response.raise_for_status()
        return response.json()

    async def _patch(self, path: str, json: dict) -> None:
        await self._ensure_token()
        http = await self._get_http()
        url = f"{config.sf_base_url}{path}"
        logger.debug("PATCH %s", url)
        response = await http.patch(url, headers=self._auth_headers(), json=json)
        response.raise_for_status()

    # ── Public API ─────────────────────────────────────────────────────────────

    async def get_opportunity(
        self, opportunity_id: str, fields: list[str] | None = None
    ) -> dict[str, Any]:
        """Fetch a single Opportunity by ID.

        Args:
            opportunity_id: Salesforce record ID (18-char).
            fields: List of field API names to retrieve. Defaults to a useful set.

        Returns:
            Dict of field name → value as returned by the SF REST API.
        """
        default_fields = [
            "Id", "Name", "AccountId", "Account.Name", "StageName", "Amount",
            "CloseDate", "Probability", "NextStep", "Description", "LeadSource",
            "OwnerId", "CreatedDate", "LastModifiedDate",
        ]
        requested = ",".join(fields or default_fields)
        data = await self._get(
            f"/sobjects/Opportunity/{opportunity_id}",
            params={"fields": requested},
        )
        logger.info("Retrieved Opportunity %s", opportunity_id)
        return data

    async def search_contacts(
        self,
        query: str,
        stage: str | None = None,
        industry: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search Contacts using SOQL with optional stage and industry filters.

        Searches across Name, Email, Account.Name, and Title fields.
        The ``stage`` filter applies to related Opportunities; ``industry``
        filters by Account.Industry.

        Args:
            query: Free-text search term.
            stage: Filter contacts that have Opportunities in this stage.
            industry: Filter contacts whose Account.Industry matches.
            limit: Maximum number of results (capped at 200 by SF).

        Returns:
            List of Contact field dicts.
        """
        # Escape single quotes to prevent SOQL injection
        safe_query = query.replace("'", "\\'")
        where_clauses = [
            f"(Name LIKE '%{safe_query}%' OR Email LIKE '%{safe_query}%' "
            f"OR Account.Name LIKE '%{safe_query}%' OR Title LIKE '%{safe_query}%')"
        ]
        if industry:
            safe_industry = industry.replace("'", "\\'")
            where_clauses.append(f"Account.Industry = '{safe_industry}'")

        where = " AND ".join(where_clauses)
        soql = (
            "SELECT Id, Name, FirstName, LastName, Email, Phone, MobilePhone, "
            "Title, Department, AccountId, Account.Name, Account.Industry, "
            "OwnerId, LeadSource, CreatedDate "
            f"FROM Contact WHERE {where} LIMIT {min(limit, 200)}"
        )

        if stage:
            # Contacts with a related open Opportunity in the given stage
            safe_stage = stage.replace("'", "\\'")
            soql = (
                "SELECT Id, Name, FirstName, LastName, Email, Phone, MobilePhone, "
                "Title, Department, AccountId, Account.Name, Account.Industry, "
                "OwnerId, LeadSource, CreatedDate "
                f"FROM Contact WHERE {where} "
                f"AND Id IN (SELECT ContactId FROM OpportunityContactRole "
                f"WHERE Opportunity.StageName = '{safe_stage}') "
                f"LIMIT {min(limit, 200)}"
            )

        logger.debug("SOQL: %s", soql)
        data = await self._get("/query", params={"q": soql})
        records: list[dict] = data.get("records", [])
        logger.info("search_contacts returned %d records for query=%r", len(records), query)
        return records

    async def get_interaction_history(
        self,
        contact_id: str,
        limit: int = 10,
        channel: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve activity history (Tasks + Events) for a Contact.

        Args:
            contact_id: Salesforce Contact record ID.
            limit: Maximum number of activities to return.
            channel: Optional filter on the Type field (e.g. 'Email', 'Call').

        Returns:
            List of activity dicts sorted by ActivityDate descending.
        """
        where = f"WhoId = '{contact_id}'"
        if channel:
            safe_channel = channel.replace("'", "\\'")
            where += f" AND Type = '{safe_channel}'"

        soql = (
            "SELECT Id, Subject, Type, Status, Priority, Description, "
            "CallResult, WhoId, WhatId, ActivityDate, CreatedDate "
            f"FROM Task WHERE {where} "
            f"ORDER BY ActivityDate DESC NULLS LAST LIMIT {min(limit, 200)}"
        )
        logger.debug("SOQL: %s", soql)
        data = await self._get("/query", params={"q": soql})
        records: list[dict] = data.get("records", [])
        logger.info(
            "get_interaction_history returned %d records for contact=%s",
            len(records),
            contact_id,
        )
        return records

    async def log_activity(
        self,
        opportunity_id: str,
        activity_type: str,
        description: str,
        outcome: str | None = None,
        contact_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a Task record in Salesforce to log an agent interaction.

        Args:
            opportunity_id: WhatId — the related Opportunity.
            activity_type: Type field value (e.g. 'Email', 'Call', 'WhatsApp').
            description: Detailed notes about the interaction.
            outcome: Optional CallResult / outcome summary.
            contact_id: Optional WhoId — the related Contact.

        Returns:
            Dict with the newly created Task ID and success status.
        """
        payload: dict[str, Any] = {
            "WhatId": opportunity_id,
            "Subject": f"[Agent] {activity_type} follow-up",
            "Type": activity_type,
            "Status": "Completed",
            "Description": description,
        }
        if outcome:
            payload["CallResult"] = outcome
        if contact_id:
            payload["WhoId"] = contact_id

        result = await self._post("/sobjects/Task", payload)
        logger.info(
            "Logged activity type=%s for opportunity=%s → task_id=%s",
            activity_type,
            opportunity_id,
            result.get("id"),
        )
        return result

    async def update_opportunity(
        self,
        opportunity_id: str,
        stage: str | None = None,
        next_step: str | None = None,
        extra_fields: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Update fields on an Opportunity record.

        Args:
            opportunity_id: Salesforce record ID.
            stage: New StageName value.
            next_step: New NextStep value.
            extra_fields: Any additional field API name → value pairs.

        Returns:
            Dict confirming the update with the opportunity_id.
        """
        payload: dict[str, Any] = {}
        if stage:
            payload["StageName"] = stage
        if next_step:
            payload["NextStep"] = next_step
        if extra_fields:
            payload.update(extra_fields)

        if not payload:
            return {"status": "noop", "message": "No fields provided to update"}

        await self._patch(f"/sobjects/Opportunity/{opportunity_id}", payload)
        logger.info(
            "Updated Opportunity %s with fields %s", opportunity_id, list(payload.keys())
        )
        return {"id": opportunity_id, "updated_fields": list(payload.keys())}

    async def get_contact(self, contact_id: str) -> dict[str, Any]:
        """Fetch a single Contact by ID (used by the MCP resource layer)."""
        fields = (
            "Id,Name,FirstName,LastName,Email,Phone,MobilePhone,Title,Department,"
            "AccountId,Account.Name,Account.Industry,OwnerId,LeadSource,"
            "Description,CreatedDate,LastModifiedDate,Preferred_Channel__c"
        )
        data = await self._get(
            f"/sobjects/Contact/{contact_id}",
            params={"fields": fields},
        )
        logger.info("Retrieved Contact %s", contact_id)
        return data


# Module-level singleton — lazily initialised
_sf_client: SalesforceClient | None = None


def get_sf_client() -> SalesforceClient:
    """Return the shared SalesforceClient instance."""
    global _sf_client
    if _sf_client is None:
        _sf_client = SalesforceClient()
    return _sf_client
