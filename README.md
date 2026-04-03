# Sales MCP Server

An MCP (Model Context Protocol) server that bridges **Salesforce CRM** with AI-powered sales follow-up agents. Agents use this server to track opportunities and reach out to prospects via **Email**, **WhatsApp**, and **Voice**, with the goal of booking discovery calls.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        AI Sales Agent                           │
│          (Claude Code / Claude Desktop / Custom Agent)          │
└────────────────────────────┬────────────────────────────────────┘
                             │ MCP Protocol (stdio or SSE)
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                    Sales MCP Server                             │
│                                                                 │
│   Tools            Resources            Prompts                 │
│   ─────            ─────────            ───────                 │
│   get_opportunity  sf://contact/{id}    draft_followup          │
│   search_contacts  catalog://offers     qualify_needs           │
│   log_activity     templates://...      discovery_agenda        │
│   send_email                                                    │
│   send_whatsapp                                                 │
│   initiate_call                                                 │
│   schedule_meeting                                              │
└──┬──────────┬────────────┬─────────────┬──────────────┬─────────┘
   │          │            │             │              │
   ▼          ▼            ▼             ▼              ▼
┌──────┐ ┌────────┐ ┌──────────┐ ┌──────────┐ ┌────────────────┐
│  SF  │ │SendGrid│ │  Twilio  │ │  Retell  │ │ Google Calendar│
│ CRM  │ │ Email  │ │  WA/Voice│ │    AI    │ │   (Meet link)  │
└──────┘ └────────┘ └──────────┘ └──────────┘ └────────────────┘
```

---

## Setup

### Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/) package manager
- Salesforce Connected App with JWT Bearer Flow configured
- Twilio account with WhatsApp Sender + Voice number
- Retell AI account with an agent configured
- Google Cloud Service Account with Calendar API + domain-wide delegation

### 1. Clone and initialise

```bash
git clone https://github.com/yourorg/sales-mcp-server
cd sales-mcp-server
uv sync
```

### 2. Configure environment variables

```bash
cp .env.example .env
# Edit .env with your real credentials
```

See `.env.example` for all required variables and documentation.

### 3. Prepare key files

```bash
mkdir -p keys

# Salesforce: generate RSA keypair
openssl genrsa -out keys/sf_private_key.pem 2048
openssl req -new -x509 -key keys/sf_private_key.pem -out keys/sf_public_cert.pem -days 730
# Upload sf_public_cert.pem to your Salesforce Connected App

# Google Calendar: download service account JSON from Google Cloud Console
# to keys/gcal_service_account.json
```

---

## Running the server

### stdio mode (Claude Code / Claude Desktop)

```bash
uv run sales-mcp
```

**Claude Desktop config** (`~/Library/Application Support/Claude/claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "sales": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/sales-mcp-server", "sales-mcp"],
      "env": {
        "MCP_TRANSPORT": "stdio"
      }
    }
  }
}
```

### SSE mode (remote HTTP agents)

```bash
MCP_TRANSPORT=sse WEBHOOK_BASE_URL=https://your-server.com uv run sales-mcp
```

For local development, use [ngrok](https://ngrok.com/) to expose the webhook endpoint:

```bash
ngrok http 8000
# Set WEBHOOK_BASE_URL=https://xxxx.ngrok-free.app in .env
```

---

## Tools

| Tool | Description |
|------|-------------|
| `get_opportunity` | Fetch a Salesforce Opportunity by ID |
| `search_contacts` | SOQL search across Contacts with optional stage/industry filters |
| `get_interaction_history` | Retrieve activity history (calls, emails, WA) for a Contact |
| `log_activity` | Create a Salesforce Task to log an agent interaction |
| `update_opportunity` | Update stage, next step, or custom fields on an Opportunity |
| `send_email` | Send an email via SendGrid (looks up address from SF) |
| `send_whatsapp` | Send a WhatsApp message via Twilio (looks up phone from SF) |
| `initiate_call` | Start an AI voice call via Twilio + Retell AI |
| `get_available_slots` | Find free time slots in the sales rep's Google Calendar |
| `schedule_meeting` | Book a meeting, send Google Meet invite, and log in SF |

---

## Resources

| URI | Description |
|-----|-------------|
| `salesforce://contact/{contact_id}` | Full Contact record from Salesforce |
| `catalog://value-offers` | Complete company value offer catalog (from `data/value_offers.yaml`) |
| `catalog://value-offers/{industry}` | Value offers filtered to a specific industry |
| `templates://followup/{channel}` | Follow-up message templates for `email`, `whatsapp`, or `voice` |

---

## Prompts

| Prompt | Description |
|--------|-------------|
| `draft_followup` | Generate a personalised follow-up message for a specific channel |
| `qualify_needs` | Analyse a call transcript to extract structured deal intelligence |
| `discovery_agenda` | Build a 45-minute discovery meeting agenda with questions |

---

## Example: Agent calls `schedule_meeting`

```python
# Agent invocation (pseudo-code showing what the agent sends to the MCP server)
result = await mcp.call_tool("schedule_meeting", {
    "contact_id": "0035g00000XyZaAAK",
    "opportunity_id": "0065g00000AbCdEEF",
    "duration_minutes": 45,
    "meeting_type": "discovery",
    "preferred_slots": [
        "2024-03-15T14:00:00Z",
        "2024-03-15T16:00:00Z",
        "2024-03-16T09:00:00Z"
    ]
})

# Successful response:
{
    "status": "success",
    "data": {
        "event_id": "abc123xyz",
        "hangout_link": "https://meet.google.com/xxx-yyyy-zzz",
        "html_link": "https://calendar.google.com/event?eid=...",
        "start": "2024-03-15T14:00:00+00:00",
        "end": "2024-03-15T14:45:00+00:00",
        "attendees": ["prospect@company.com", "rep@yourcompany.com"],
        "meeting_type": "discovery",
        "contact_id": "0035g00000XyZaAAK",
        "contact_name": "María García",
        "opportunity_id": "0065g00000AbCdEEF",
        "sf_task_id": "00T5g00000BcDeFFG"
    },
    "timestamp": "2024-03-01T10:23:45.123456+00:00"
}
```

---

## Running tests

```bash
uv run pytest
```

With coverage:

```bash
uv run pytest --cov=sales_mcp --cov-report=term-missing
```

---

## Project structure

```
sales-mcp-server/
├── pyproject.toml          # Project metadata and dependencies
├── .env.example            # Environment variable template
├── data/
│   ├── value_offers.yaml   # Company value offer catalog
│   └── templates.yaml      # Follow-up message templates
├── keys/                   # Private keys (gitignored)
├── src/
│   └── sales_mcp/
│       ├── server.py       # FastMCP server — tools, resources, prompts
│       ├── config.py       # Settings validation (pydantic-settings)
│       ├── integrations/
│       │   ├── salesforce.py    # Salesforce REST API client (JWT Bearer)
│       │   ├── sendgrid.py      # SendGrid Email API client
│       │   ├── twilio_wa.py     # Twilio WhatsApp client
│       │   ├── twilio_voice.py  # Twilio Voice + Retell AI client
│       │   └── gcal.py          # Google Calendar API client
│       └── models/
│           ├── opportunity.py   # Salesforce Opportunity model
│           ├── contact.py       # Salesforce Contact model
│           └── activity.py      # Salesforce Activity model
└── tests/
    ├── test_tools.py         # Tool unit tests (mocked integrations)
    └── test_integrations.py  # Integration tests (SOQL, API payloads)
```

---

## Error handling

All tools return a structured dict. Exceptions are never propagated raw to the agent:

```json
// Success
{"status": "success", "data": {...}, "timestamp": "2024-03-01T10:00:00Z"}

// Error
{"status": "error", "error_code": "SF_TIMEOUT", "message": "Salesforce did not respond within 10s. Retry.", "timestamp": "2024-03-01T10:00:00Z"}
```
