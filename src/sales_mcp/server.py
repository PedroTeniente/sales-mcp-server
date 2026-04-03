"""
server.py — FastMCP server entry point for the Sales MCP Server.

Registers all MCP primitives:
  • Tools      — side-effectful actions agents can invoke
  • Resources  — read-only data sources agents can read
  • Prompts    — reusable reasoning templates for agents

Supports two transports configured via MCP_TRANSPORT env var:
  • stdio  — for Claude Code / Claude Desktop (default)
  • sse    — for remote agents over HTTP

Webhook endpoints (Retell AI call-completed, Twilio TwiML) are served
on a lightweight ASGI app that runs alongside the MCP SSE server.
"""

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from mcp.server.fastmcp import FastMCP
from mcp.types import TextContent

from sales_mcp.config import config
from sales_mcp.integrations.gcal import get_gcal_client
from sales_mcp.integrations.salesforce import get_sf_client
from sales_mcp.integrations.sendgrid import get_sendgrid_client
from sales_mcp.integrations.twilio_voice import get_twilio_voice_client
from sales_mcp.integrations.twilio_wa import get_twilio_wa_client

logger = logging.getLogger(__name__)

# ── FastMCP application ────────────────────────────────────────────────────────

mcp = FastMCP(
    name="sales-mcp-server",
    instructions=(
        "You are connected to a Sales MCP Server that bridges Salesforce CRM "
        "with Email, WhatsApp, Voice, and Google Calendar. "
        "Use the available tools to follow up with prospects, log activities, "
        "and schedule discovery meetings. Always log every outreach action "
        "in Salesforce using log_activity after sending emails, WhatsApp "
        "messages, or completing calls."
    ),
)

# ── Utility helpers ────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _success(data: Any) -> dict[str, Any]:
    return {"status": "success", "data": data, "timestamp": _now_iso()}


def _error(code: str, message: str) -> dict[str, Any]:
    logger.warning("Tool error [%s]: %s", code, message)
    return {"status": "error", "error_code": code, "message": message, "timestamp": _now_iso()}


def _load_yaml_catalog() -> dict[str, Any]:
    """Load the value-offers YAML catalog from the data/ directory."""
    catalog_path = Path(__file__).parent.parent.parent / "data" / "value_offers.yaml"
    if not catalog_path.exists():
        return {}
    with catalog_path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _load_templates() -> dict[str, Any]:
    """Load follow-up message templates from the data/ directory."""
    templates_path = Path(__file__).parent.parent.parent / "data" / "templates.yaml"
    if not templates_path.exists():
        return {}
    with templates_path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


# ══════════════════════════════════════════════════════════════════════════════
# TOOLS — Salesforce Read
# ══════════════════════════════════════════════════════════════════════════════

@mcp.tool()
async def get_opportunity(opportunity_id: str, fields: list[str] | None = None) -> dict[str, Any]:
    """Retrieve a Salesforce Opportunity record by ID.

    Returns the opportunity's stage, amount, close date, next steps, and any
    other requested fields. Use this before reaching out to a prospect so you
    have full context on the deal.

    Args:
        opportunity_id: 18-character Salesforce Opportunity record ID.
        fields: Optional list of Salesforce API field names to fetch.
                Defaults to a standard set covering stage, amount, dates, etc.

    Returns:
        Opportunity field values as a flat dict, or an error dict on failure.
    """
    logger.info("Tool: get_opportunity | id=%s fields=%s", opportunity_id, fields)
    try:
        sf = get_sf_client()
        data = await sf.get_opportunity(opportunity_id, fields)
        return _success(data)
    except Exception as exc:
        return _error("SF_GET_OPPORTUNITY_FAILED", str(exc))


@mcp.tool()
async def search_contacts(
    query: str,
    stage: str | None = None,
    industry: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Search Salesforce Contacts by name, email, account name, or title.

    Optionally filter by the stage of their related Opportunities or by
    their Account's industry. Use this to identify prospects to follow up with.

    Args:
        query: Free-text search string (matched against name, email, account, title).
        stage: Optional Opportunity stage filter (e.g. "Qualification", "Needs Analysis").
        industry: Optional Account.Industry filter (e.g. "Technology", "Healthcare").
        limit: Maximum number of contacts to return (1–200, default 20).

    Returns:
        List of Contact field dicts, or a single error dict in a list on failure.
    """
    logger.info(
        "Tool: search_contacts | query=%r stage=%s industry=%s limit=%d",
        query, stage, industry, limit,
    )
    try:
        sf = get_sf_client()
        records = await sf.search_contacts(query, stage, industry, limit)
        return records
    except Exception as exc:
        return [_error("SF_SEARCH_CONTACTS_FAILED", str(exc))]


@mcp.tool()
async def get_interaction_history(
    contact_id: str,
    limit: int = 10,
    channel: str | None = None,
) -> list[dict[str, Any]]:
    """Retrieve the activity history for a Salesforce Contact.

    Returns logged calls, emails, WhatsApp messages, meetings, and notes,
    sorted newest first. Use this to understand the full follow-up history
    before crafting a personalised outreach message.

    Args:
        contact_id: 18-character Salesforce Contact record ID.
        limit: Maximum number of activities to return (default 10).
        channel: Optional filter by interaction type: "Email", "Call",
                 "WhatsApp", "Meeting", "Note".

    Returns:
        List of Activity field dicts, or a single error dict in a list on failure.
    """
    logger.info(
        "Tool: get_interaction_history | contact=%s limit=%d channel=%s",
        contact_id, limit, channel,
    )
    try:
        sf = get_sf_client()
        records = await sf.get_interaction_history(contact_id, limit, channel)
        return records
    except Exception as exc:
        return [_error("SF_HISTORY_FAILED", str(exc))]


# ══════════════════════════════════════════════════════════════════════════════
# TOOLS — Salesforce Write
# ══════════════════════════════════════════════════════════════════════════════

@mcp.tool()
async def log_activity(
    opportunity_id: str,
    activity_type: str,
    description: str,
    outcome: str | None = None,
    contact_id: str | None = None,
) -> dict[str, Any]:
    """Log an agent interaction as a Task in Salesforce.

    ALWAYS call this tool after every outreach action (email, WhatsApp, call)
    to maintain a complete audit trail of agent activity in the CRM.

    Args:
        opportunity_id: Salesforce Opportunity record ID (WhatId relation).
        activity_type: Type of interaction: "Email", "WhatsApp", "Call",
                       "Meeting", "Note", "Demo", "Follow-Up".
        description: Detailed notes about the interaction — what was said/sent,
                     key points, prospect reactions.
        outcome: Optional outcome label: "Interested", "Not Interested",
                 "Left Voicemail", "No Answer", "Scheduled Meeting", etc.
        contact_id: Optional Salesforce Contact ID (WhoId relation).

    Returns:
        Dict with the newly created Salesforce Task ID, or an error dict.
    """
    logger.info(
        "Tool: log_activity | opp=%s type=%s outcome=%s",
        opportunity_id, activity_type, outcome,
    )
    try:
        sf = get_sf_client()
        result = await sf.log_activity(
            opportunity_id, activity_type, description, outcome, contact_id
        )
        return _success(result)
    except Exception as exc:
        return _error("SF_LOG_ACTIVITY_FAILED", str(exc))


@mcp.tool()
async def update_opportunity(
    opportunity_id: str,
    stage: str | None = None,
    next_step: str | None = None,
    extra_fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Update fields on a Salesforce Opportunity record.

    Use this to advance the deal stage after a successful interaction or to
    record the next planned action. At least one of stage, next_step, or
    extra_fields must be provided.

    Args:
        opportunity_id: 18-character Salesforce Opportunity record ID.
        stage: New pipeline stage (e.g. "Needs Analysis", "Proposal/Price Quote").
        next_step: Description of the next planned action.
        extra_fields: Dict of any additional Salesforce field API names and values
                      to update (e.g. {"Amount": 50000, "Description": "..."}).

    Returns:
        Dict confirming which fields were updated, or an error dict.
    """
    logger.info(
        "Tool: update_opportunity | id=%s stage=%s next_step=%s",
        opportunity_id, stage, next_step,
    )
    try:
        sf = get_sf_client()
        result = await sf.update_opportunity(opportunity_id, stage, next_step, extra_fields)
        return _success(result)
    except Exception as exc:
        return _error("SF_UPDATE_OPPORTUNITY_FAILED", str(exc))


# ══════════════════════════════════════════════════════════════════════════════
# TOOLS — Communication Channels
# ══════════════════════════════════════════════════════════════════════════════

@mcp.tool()
async def send_email(
    contact_id: str,
    subject: str,
    body: str,
    template_id: str | None = None,
) -> dict[str, Any]:
    """Send an email to a Salesforce Contact via SendGrid.

    Fetches the contact's email address from Salesforce, then sends the email.
    When template_id is provided, the body parameter is ignored and the
    SendGrid Dynamic Template is used instead.

    After calling this tool, call log_activity() to record the email in SF.

    Args:
        contact_id: Salesforce Contact ID (used to look up email address).
        subject: Email subject line.
        body: Plain text email body (used when no template_id is given).
        template_id: Optional SendGrid Dynamic Template ID.

    Returns:
        Dict with SendGrid message_id and delivery status, or an error dict.
    """
    logger.info("Tool: send_email | contact=%s template=%s", contact_id, template_id)
    try:
        sf = get_sf_client()
        contact = await sf.get_contact(contact_id)

        to_email: str = contact.get("Email", "")
        to_name: str = contact.get("Name", "")

        if not to_email:
            return _error("NO_EMAIL", f"Contact {contact_id} has no Email address in Salesforce.")

        sg = get_sendgrid_client()
        result = await sg.send_email(
            to_email=to_email,
            to_name=to_name,
            subject=subject,
            body=body,
            template_id=template_id,
        )
        return _success({**result, "contact_id": contact_id, "contact_name": to_name})
    except Exception as exc:
        return _error("SEND_EMAIL_FAILED", str(exc))


@mcp.tool()
async def send_whatsapp(
    contact_id: str,
    message: str,
    media_url: str | None = None,
) -> dict[str, Any]:
    """Send a WhatsApp message to a Salesforce Contact via Twilio.

    Fetches the contact's mobile phone number from Salesforce, then sends
    the WhatsApp message. Optionally attaches an image or PDF.

    After calling this tool, call log_activity() to record the message in SF.

    Args:
        contact_id: Salesforce Contact ID (used to look up mobile phone).
        message: Text body of the WhatsApp message (max 4096 chars).
        media_url: Optional publicly accessible URL of an image or PDF
                   to attach (JPEG, PNG, PDF are supported by WhatsApp).

    Returns:
        Dict with Twilio message SID and delivery status, or an error dict.
    """
    logger.info("Tool: send_whatsapp | contact=%s media=%s", contact_id, media_url)
    try:
        sf = get_sf_client()
        contact = await sf.get_contact(contact_id)

        phone: str = contact.get("MobilePhone") or contact.get("Phone", "")
        contact_name: str = contact.get("Name", "")

        if not phone:
            return _error(
                "NO_PHONE",
                f"Contact {contact_id} has no Mobile or Phone number in Salesforce.",
            )

        wa = get_twilio_wa_client()
        result = await wa.send_message(phone, message, media_url)
        return _success({**result, "contact_id": contact_id, "contact_name": contact_name})
    except Exception as exc:
        return _error("SEND_WHATSAPP_FAILED", str(exc))


@mcp.tool()
async def initiate_call(
    contact_id: str,
    script_id: str,
    callback_url: str | None = None,
) -> dict[str, Any]:
    """Initiate an AI voice call to a Salesforce Contact via Twilio + Retell AI.

    The Retell AI agent will conduct the call using the specified script.
    After the call completes, a webhook at WEBHOOK_BASE_URL/webhooks/call-completed
    receives the transcript and outcome, which are then automatically logged
    in Salesforce.

    Args:
        contact_id: Salesforce Contact ID (used to look up phone number and metadata).
        script_id: Retell AI agent script ID to use for the call. Pass the
                   default agent ID from config, or a specific script ID for
                   targeted outreach (demo follow-up, re-engagement, etc.).
        callback_url: Override for the post-call webhook URL. Defaults to the
                      server's configured WEBHOOK_BASE_URL/webhooks/call-completed.

    Returns:
        Dict with Twilio call SID, Retell call ID, and status, or an error dict.
    """
    logger.info("Tool: initiate_call | contact=%s script=%s", contact_id, script_id)
    try:
        sf = get_sf_client()
        contact = await sf.get_contact(contact_id)

        phone: str = contact.get("MobilePhone") or contact.get("Phone", "")
        if not phone:
            return _error(
                "NO_PHONE",
                f"Contact {contact_id} has no phone number in Salesforce.",
            )

        metadata = {
            "contact_id": contact_id,
            "contact_name": contact.get("Name", ""),
            "company": contact.get("Account.Name") or contact.get("AccountId", ""),
            "title": contact.get("Title", ""),
        }

        voice = get_twilio_voice_client()
        result = await voice.initiate_call(phone, script_id, callback_url, metadata)
        return _success({**result, "contact_id": contact_id})
    except Exception as exc:
        return _error("INITIATE_CALL_FAILED", str(exc))


# ══════════════════════════════════════════════════════════════════════════════
# TOOLS — Scheduling
# ══════════════════════════════════════════════════════════════════════════════

@mcp.tool()
async def get_available_slots(
    date_from: str,
    date_to: str,
    duration_minutes: int = 45,
) -> list[str]:
    """Retrieve available time slots in the sales rep's Google Calendar.

    Returns free slots within working hours (09:00–18:00 UTC) in the given
    date range. Use this before proposing meeting times to a prospect.

    Args:
        date_from: Start of the search window as ISO 8601 UTC string
                   (e.g. "2024-03-01T00:00:00Z").
        date_to: End of the search window as ISO 8601 UTC string
                 (e.g. "2024-03-05T23:59:59Z").
        duration_minutes: Required meeting duration in minutes (default 45).

    Returns:
        List of ISO 8601 datetime strings representing available slot start times.
    """
    logger.info(
        "Tool: get_available_slots | from=%s to=%s duration=%d",
        date_from, date_to, duration_minutes,
    )
    try:
        gcal = get_gcal_client()
        # gcal uses the sync google client — run in executor to avoid blocking
        loop = asyncio.get_event_loop()
        slots = await loop.run_in_executor(
            None, gcal.get_available_slots, date_from, date_to, duration_minutes
        )
        return slots
    except Exception as exc:
        logger.error("get_available_slots failed: %s", exc)
        return []


@mcp.tool()
async def schedule_meeting(
    contact_id: str,
    opportunity_id: str,
    duration_minutes: int = 45,
    meeting_type: str = "discovery",
    preferred_slots: list[str] | None = None,
) -> dict[str, Any]:
    """Schedule a Google Calendar meeting with a prospect and log it in Salesforce.

    Picks the first available slot from preferred_slots (or from the next
    7 days if none are provided), creates the calendar event with a Google
    Meet link, invites the prospect and the sales rep, and logs the meeting
    in Salesforce.

    Args:
        contact_id: Salesforce Contact ID — determines who is invited.
        opportunity_id: Salesforce Opportunity ID — used to name the event and
                        log the activity.
        duration_minutes: Meeting length in minutes (default 45).
        meeting_type: Purpose label shown in the event title: "discovery",
                      "demo", "proposal", "follow-up" (default "discovery").
        preferred_slots: Ordered list of ISO 8601 UTC datetime strings the agent
                         wants to book. The first available slot is used.
                         If omitted, the next free slot in the upcoming 7 days
                         is used.

    Returns:
        Dict with event_id, Google Meet hangout_link, start, end, and the
        Salesforce Task ID for the logged activity, or an error dict.
    """
    logger.info(
        "Tool: schedule_meeting | contact=%s opp=%s type=%s duration=%d",
        contact_id, opportunity_id, meeting_type, duration_minutes,
    )
    try:
        sf = get_sf_client()
        contact = await sf.get_contact(contact_id)
        opportunity = await sf.get_opportunity(opportunity_id)

        contact_email: str = contact.get("Email", "")
        contact_name: str = contact.get("Name", "")
        opp_name: str = opportunity.get("Name", opportunity_id)

        if not contact_email:
            return _error(
                "NO_EMAIL",
                f"Contact {contact_id} has no email address. Cannot send calendar invite.",
            )

        gcal = get_gcal_client()
        loop = asyncio.get_event_loop()

        # Determine which slot to book
        chosen_slot: str | None = None

        if preferred_slots:
            # Verify at least one preferred slot is actually free
            for slot in preferred_slots:
                # Parse slot to determine its date range
                from datetime import timedelta
                from datetime import datetime as _dt
                slot_dt = _dt.fromisoformat(slot.replace("Z", "+00:00"))
                slot_end = (slot_dt + timedelta(minutes=duration_minutes)).isoformat()
                free = await loop.run_in_executor(
                    None, gcal.get_available_slots, slot, slot_end, duration_minutes
                )
                if free:
                    chosen_slot = slot
                    break

        if not chosen_slot:
            # Fall back to first available in next 7 days
            from datetime import timedelta, timezone
            now_utc = datetime.now(timezone.utc)
            end_utc = now_utc + timedelta(days=7)
            slots = await loop.run_in_executor(
                None,
                gcal.get_available_slots,
                now_utc.isoformat(),
                end_utc.isoformat(),
                duration_minutes,
            )
            if not slots:
                return _error(
                    "NO_SLOTS",
                    "No available time slots found in the next 7 days. "
                    "Try a wider date range or check the calendar.",
                )
            chosen_slot = slots[0]

        # Create the calendar event
        event = await loop.run_in_executor(
            None,
            gcal.create_meeting,
            contact_email,
            contact_name,
            opp_name,
            chosen_slot,
            duration_minutes,
            meeting_type,
            f"Sales {meeting_type} meeting for opportunity: {opp_name}",
        )

        # Log the scheduled meeting in Salesforce
        task_result = await sf.log_activity(
            opportunity_id=opportunity_id,
            activity_type="Meeting",
            description=(
                f"Scheduled {meeting_type} meeting with {contact_name} "
                f"at {chosen_slot}. Google Meet: {event.get('hangout_link', '')}"
            ),
            outcome="Scheduled Meeting",
            contact_id=contact_id,
        )

        return _success(
            {
                **event,
                "meeting_type": meeting_type,
                "contact_id": contact_id,
                "contact_name": contact_name,
                "opportunity_id": opportunity_id,
                "sf_task_id": task_result.get("id"),
            }
        )
    except Exception as exc:
        return _error("SCHEDULE_MEETING_FAILED", str(exc))


# ══════════════════════════════════════════════════════════════════════════════
# RESOURCES
# ══════════════════════════════════════════════════════════════════════════════

@mcp.resource("salesforce://contact/{contact_id}")
async def get_contact(contact_id: str) -> str:
    """Salesforce Contact record for the given contact ID.

    Returns full contact details including name, email, phone, company,
    industry, and communication preferences.
    """
    try:
        sf = get_sf_client()
        contact = await sf.get_contact(contact_id)
        import json
        return json.dumps(contact, indent=2, default=str)
    except Exception as exc:
        return f"Error loading contact {contact_id}: {exc}"


@mcp.resource("catalog://value-offers")
async def get_value_offers() -> str:
    """Complete catalog of company value offers organised by product/service.

    Use this to understand the full portfolio before speaking with a prospect,
    so you can identify relevant solutions to mention in outreach messages.
    """
    catalog = _load_yaml_catalog()
    if not catalog:
        return "Value offers catalog not found. Create data/value_offers.yaml."
    import json
    return json.dumps(catalog, indent=2, ensure_ascii=False)


@mcp.resource("catalog://value-offers/{industry}")
async def get_offers_by_industry(industry: str) -> str:
    """Value offers filtered to a specific industry vertical.

    Returns the subset of the value offer catalog most relevant to the
    given industry (e.g. "Technology", "Healthcare", "Retail").
    """
    catalog = _load_yaml_catalog()
    industries: dict = catalog.get("by_industry", {})
    normalized = industry.lower()

    # Fuzzy match: accept partial names
    matches = {
        k: v for k, v in industries.items() if normalized in k.lower() or k.lower() in normalized
    }

    if not matches:
        all_industries = list(industries.keys())
        return (
            f"No offers found for industry '{industry}'. "
            f"Available industries: {', '.join(all_industries)}"
        )

    import json
    return json.dumps(matches, indent=2, ensure_ascii=False)


@mcp.resource("templates://followup/{channel}")
async def get_followup_template(channel: str) -> str:
    """Follow-up message templates for the specified outreach channel.

    Available channels: email, whatsapp, voice

    Returns a set of templates with subject lines, body copy, and
    personalisation placeholders ({contact_name}, {company}, {pain_point}, etc.).
    """
    templates = _load_templates()
    channel_templates = templates.get(channel.lower(), {})

    if not channel_templates:
        available = list(templates.keys())
        return (
            f"No templates found for channel '{channel}'. "
            f"Available channels: {', '.join(available) or 'none — create data/templates.yaml'}"
        )

    import json
    return json.dumps(channel_templates, indent=2, ensure_ascii=False)


# ══════════════════════════════════════════════════════════════════════════════
# PROMPTS
# ══════════════════════════════════════════════════════════════════════════════

@mcp.prompt()
def draft_followup(
    contact_name: str,
    company: str,
    channel: str,
    last_interaction: str,
    pain_points: list[str],
) -> str:
    """Generate a personalised follow-up message for a specific prospect and channel.

    Args:
        contact_name: Full name of the prospect (e.g. "María García").
        company: Prospect's company name.
        channel: Outreach channel: "email", "whatsapp", or "voice".
        last_interaction: Brief description of the last touchpoint
                          (e.g. "Cold email sent 3 days ago — no reply").
        pain_points: List of known prospect challenges or needs detected
                     in previous interactions.
    """
    pain_points_str = "\n".join(f"  - {p}" for p in pain_points) if pain_points else "  - (none identified yet)"

    channel_guidance = {
        "email": (
            "Write a professional, concise email (3–4 short paragraphs). "
            "Include a clear subject line. End with a specific call-to-action "
            "proposing a 30-minute discovery call."
        ),
        "whatsapp": (
            "Write a short, conversational WhatsApp message (2–3 sentences max). "
            "Keep it informal but professional. Use the prospect's first name. "
            "End with a simple yes/no question to lower friction."
        ),
        "voice": (
            "Write a voice call script with: opening hook (5 sec), "
            "context reminder (10 sec), value proposition tied to their pain points (20 sec), "
            "and a clear ask (10 sec). Include natural transitions and a voicemail version."
        ),
    }.get(channel.lower(), "Write an appropriate follow-up message for this channel.")

    return f"""You are a skilled B2B sales development representative.

Draft a personalised follow-up message for the following prospect:

**Prospect:** {contact_name}
**Company:** {company}
**Channel:** {channel.upper()}
**Last interaction:** {last_interaction}

**Known pain points / needs:**
{pain_points_str}

**Channel-specific guidance:**
{channel_guidance}

**Instructions:**
1. Reference the last interaction naturally — don't pretend it didn't happen.
2. Connect at least one pain point to a specific, tangible benefit (not a generic claim).
3. Keep the tone warm and human, not corporate or salesy.
4. The goal is to book a 30-45 minute discovery call — focus every line on getting there.
5. Do NOT use clichés like "Hope this finds you well" or "I wanted to follow up".

Write the final message ready to send, then provide a one-line rationale for
your main personalisation choice."""


@mcp.prompt()
def qualify_needs(
    transcript: str,
    industry: str,
    company_size: str,
) -> str:
    """Analyse a call or meeting transcript to extract and qualify prospect needs.

    Identifies pain points, decision criteria, budget signals, timeline,
    stakeholders, and maps findings to company value offers.

    Args:
        transcript: Full text transcript of the call or meeting.
        industry: Prospect's industry vertical (e.g. "Retail", "FinTech").
        company_size: Company size descriptor (e.g. "50–200 employees", "Enterprise").
    """
    return f"""You are an expert sales qualification analyst.

Analyse the following call/meeting transcript and extract structured intelligence:

**Industry:** {industry}
**Company size:** {company_size}

**Transcript:**
---
{transcript}
---

Provide your analysis in the following JSON structure:

```json
{{
  "pain_points": ["list of identified challenges/frustrations"],
  "desired_outcomes": ["what the prospect wants to achieve"],
  "current_solutions": ["tools/processes they use today"],
  "decision_criteria": ["factors that will drive their buying decision"],
  "budget_signals": "any mentions of budget, cost sensitivity, or ROI expectations",
  "timeline": "when they need a solution / urgency level",
  "stakeholders": [
    {{"name": "...", "role": "...", "influence": "champion/blocker/influencer/end-user"}}
  ],
  "buying_stage": "awareness/consideration/decision",
  "recommended_value_offers": ["which of our solutions best match their needs"],
  "next_best_action": "concrete recommended next step",
  "qualification_score": 0,
  "qualification_rationale": "why this score (BANT or MEDDIC framework)"
}}
```

Score 0–10 where:
- 0–3: Not qualified (wrong fit, no budget, no urgency)
- 4–6: Potentially qualified (needs more information)
- 7–10: Highly qualified (clear pain, budget, authority, timeline)"""


@mcp.prompt()
def discovery_agenda(
    contact_name: str,
    detected_needs: list[str],
    value_offers: list[str],
) -> str:
    """Generate a structured agenda for an upcoming discovery meeting.

    Creates a time-boxed agenda that guides the conversation from rapport
    building through need exploration to solution mapping, maximising the
    value of the 45-minute call.

    Args:
        contact_name: Prospect's first name (for personalisation).
        detected_needs: List of pain points or needs identified in prior interactions.
        value_offers: List of company value offers relevant to this prospect.
    """
    needs_str = "\n".join(f"  {i+1}. {n}" for i, n in enumerate(detected_needs))
    offers_str = "\n".join(f"  - {o}" for o in value_offers)

    return f"""You are a senior sales strategist preparing for a discovery meeting.

Create a detailed, time-boxed agenda for a 45-minute discovery call with {contact_name}.

**Context — Detected needs / pain points:**
{needs_str if needs_str else "  (To be uncovered during the call)"}

**Relevant value offers to explore:**
{offers_str if offers_str else "  (Full portfolio available — identify best fit)"}

**Deliverable:**
Generate a complete discovery meeting agenda with:

1. **Pre-call preparation checklist** (5 items max)
   - Research to do before the call
   - Materials/demos to have ready

2. **Meeting agenda** (time-boxed to 45 min):
   - Welcome & agenda confirmation (2 min)
   - Rapport & context setting (3 min)
   - [Your designed sections here with time allocations]
   - Next steps agreement (5 min)

3. **Discovery questions** (10–15 questions):
   - Situation questions (understand current state)
   - Problem questions (surface pain points)
   - Implication questions (explore consequences)
   - Need-payoff questions (tie to value)

4. **Success criteria for this call:**
   - What outcome makes this a successful discovery?
   - What information must we gather?

5. **Objection preparation:**
   - Top 3 likely objections and how to handle them

Format as a clean, ready-to-use document the sales rep can follow during the call."""


# ══════════════════════════════════════════════════════════════════════════════
# WEBHOOK HANDLER (Retell AI call-completed)
# ══════════════════════════════════════════════════════════════════════════════

async def handle_call_completed_webhook(body: dict[str, Any]) -> dict[str, Any]:
    """Process a Retell AI post-call webhook and log the transcript in Salesforce.

    Expected Retell payload fields:
      - call_id: Retell call ID
      - transcript: Full conversation transcript text
      - call_duration_seconds: Integer
      - call_status: "ended" | "error"
      - retell_llm_dynamic_variables: Dict with contact_id, opportunity_id
      - call_analysis: Dict with summary, sentiment, custom fields

    This function is called from the ASGI webhook route in server startup.
    """
    logger.info(
        "Webhook: call-completed | call_id=%s status=%s",
        body.get("call_id"),
        body.get("call_status"),
    )

    metadata: dict = body.get("retell_llm_dynamic_variables", {})
    contact_id: str = metadata.get("contact_id", "")
    opportunity_id: str = metadata.get("opportunity_id", "")
    transcript: str = body.get("transcript", "")
    duration: int = body.get("call_duration_seconds", 0)
    analysis: dict = body.get("call_analysis", {})
    outcome: str = analysis.get("call_summary", "AI voice call completed")

    description = (
        f"AI Voice Call — Duration: {duration}s\n\n"
        f"Outcome: {outcome}\n\n"
        f"Transcript:\n{transcript}"
    )

    if not opportunity_id:
        logger.warning("call-completed webhook missing opportunity_id in metadata")
        return {"status": "skipped", "reason": "no opportunity_id in metadata"}

    sf = get_sf_client()
    task = await sf.log_activity(
        opportunity_id=opportunity_id,
        activity_type="Call",
        description=description,
        outcome=outcome,
        contact_id=contact_id or None,
    )
    logger.info("Call transcript logged to SF | task_id=%s", task.get("id"))
    return {"status": "ok", "sf_task_id": task.get("id")}


# ══════════════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════

def main() -> None:
    """Start the MCP server with the transport configured in MCP_TRANSPORT."""
    transport = config.mcp_transport
    logger.info("Starting Sales MCP Server (transport=%s)", transport)

    if transport == "sse":
        mcp.run(transport="sse")
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
