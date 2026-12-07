"""
Google Calendar + Gmail access via OAuth — separate from your Gemini API key.
Needs a one-time setup (see README: "Setting up Calendar + Gmail access")
where you create a credentials.json from Google Cloud Console and drop it in
this folder. The first time you actually use one of these, a browser window
opens for you to sign in and approve access; after that, a token.json is
cached here so it won't ask again.

Anything that sends, creates, edits, or deletes something always asks you to
say "yes" out loud first, via voice.confirm() — same pattern as running a
shell command or writing a file.
"""

import os
import base64
import datetime
from email.message import EmailMessage

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

import dashboard_bridge
import voice

# calendar: full read/write so events can be created, edited, and deleted.
# gmail.readonly: read your inbox.
# gmail.compose: create/send drafts, without giving broader inbox-modify access.
# gmail.modify: needed to move a message to Trash (reversible — not permanent
# delete; Gmail keeps trashed mail for 30 days before it's gone for good).
SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.modify",
]

_HERE = os.path.dirname(os.path.abspath(__file__))
CREDENTIALS_FILE = os.path.join(_HERE, "credentials.json")
TOKEN_FILE = os.path.join(_HERE, "token.json")

_creds = None


def _get_credentials():
    global _creds

    if _creds and _creds.valid:
        return _creds

    if _creds is None and os.path.exists(TOKEN_FILE):
        _creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
        if _creds and set(SCOPES) - set(_creds.scopes or []):
            # cached token doesn't cover everything currently needed
            # (e.g. it was created before edit/send were added) — re-auth.
            _creds = None

    if not _creds or not _creds.valid:
        refreshed = False
        if _creds and _creds.expired and _creds.refresh_token:
            try:
                _creds.refresh(Request())
                refreshed = True
            except Exception as exc:
                # 2026-10-23 (system check): "invalid_grant: Token has been
                # expired or revoked" broke every Gmail/Calendar call. Google
                # expires sign-ins for apps left in "Testing" mode after 7
                # days. Keep the old token aside and sign in again.
                print(f"[google] Saved sign-in no longer works ({exc}); opening Google sign-in again.")
                try:
                    os.replace(TOKEN_FILE, TOKEN_FILE.replace(".json", ".expired.json"))
                except OSError:
                    pass
                _creds = None
        if not refreshed:
            if not os.path.exists(CREDENTIALS_FILE):
                raise RuntimeError(
                    "credentials.json not found in the jarvis folder. See the "
                    "README section 'Setting up Calendar + Gmail access' to "
                    "create one — it's a one-time Google Cloud Console step."
                )
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            _creds = flow.run_local_server(port=0)
        with open(TOKEN_FILE, "w", encoding="utf-8") as f:
            f.write(_creds.to_json())

    return _creds


# ---------------------------------------------------------------------------
# Calendar — read
# ---------------------------------------------------------------------------

def get_calendar_events(max_results: int = 5) -> str:
    """Returns your next few upcoming Google Calendar events, and refreshes
    the dashboard panel with them."""
    try:
        service = build("calendar", "v3", credentials=_get_credentials(), cache_discovery=False)
        now = datetime.datetime.utcnow().isoformat() + "Z"
        result = (
            service.events()
            .list(calendarId="primary", timeMin=now, maxResults=max_results,
                  singleEvents=True, orderBy="startTime")
            .execute()
        )
        events = result.get("items", [])
        if not events:
            summary = "No upcoming events found."
        else:
            lines = []
            for e in events:
                start = e["start"].get("dateTime", e["start"].get("date"))
                lines.append(f"{e.get('summary', '(no title)')} — {start}")
            summary = "\n".join(lines)
    except Exception as e:
        summary = f"Couldn't fetch calendar events: {e}"

    dashboard_bridge.push_panel("Calendar", summary)
    return summary


def _find_upcoming_event(query: str):
    service = build("calendar", "v3", credentials=_get_credentials(), cache_discovery=False)
    now = datetime.datetime.utcnow().isoformat() + "Z"
    result = (
        service.events()
        .list(calendarId="primary", timeMin=now, q=query, maxResults=5,
              singleEvents=True, orderBy="startTime")
        .execute()
    )
    items = result.get("items", [])
    return items[0] if items else None


# ---------------------------------------------------------------------------
# Calendar — write
# ---------------------------------------------------------------------------

def create_calendar_event(summary: str, start_iso: str, end_iso: str, description: str = "") -> str:
    """Creates a new Google Calendar event, after asking you to confirm the
    details out loud first.

    Args:
        summary: Short title of the event.
        start_iso: Start time in ISO 8601 format, e.g. "2026-07-10T15:00:00".
        end_iso: End time in ISO 8601 format, e.g. "2026-07-10T16:00:00".
        description: Optional longer description for the event.
    """
    if not voice.confirm(f"I want to create a calendar event called '{summary}', from {start_iso} to {end_iso}."):
        return "Event creation was not confirmed, so I skipped it."
    try:
        service = build("calendar", "v3", credentials=_get_credentials(), cache_discovery=False)
        event = {
            "summary": summary,
            "description": description,
            "start": {"dateTime": start_iso},
            "end": {"dateTime": end_iso},
        }
        created = service.events().insert(calendarId="primary", body=event).execute()
        dashboard_bridge.push_panel("Calendar", f"Created: {created.get('summary')}")
        return f"Created the event '{created.get('summary')}'."
    except Exception as e:
        return f"Couldn't create the event: {e}"


def edit_calendar_event(query: str, new_summary: str = "", new_start_iso: str = "", new_end_iso: str = "") -> str:
    """Edits an existing upcoming calendar event matched by title, after
    asking you to confirm the change out loud first.

    Args:
        query: Text to search for in your upcoming events' titles, e.g. "dentist".
        new_summary: New title, if renaming it. Leave blank to keep as-is.
        new_start_iso: New start time (ISO 8601). Leave blank to keep as-is.
        new_end_iso: New end time (ISO 8601). Leave blank to keep as-is.
    """
    try:
        event = _find_upcoming_event(query)
        if not event:
            return f"Couldn't find an upcoming event matching '{query}'."

        changes = []
        if new_summary:
            changes.append(f"rename it to '{new_summary}'")
        if new_start_iso:
            changes.append(f"change the start time to {new_start_iso}")
        if new_end_iso:
            changes.append(f"change the end time to {new_end_iso}")
        change_text = " and ".join(changes) if changes else "update it"

        if not voice.confirm(f"I found the event '{event.get('summary')}'. I want to {change_text}."):
            return "Edit was not confirmed, so I skipped it."

        if new_summary:
            event["summary"] = new_summary
        if new_start_iso:
            event["start"] = {"dateTime": new_start_iso}
        if new_end_iso:
            event["end"] = {"dateTime": new_end_iso}

        service = build("calendar", "v3", credentials=_get_credentials(), cache_discovery=False)
        updated = service.events().update(
            calendarId="primary", eventId=event["id"], body=event
        ).execute()
        dashboard_bridge.push_panel("Calendar", f"Updated: {updated.get('summary')}")
        return f"Updated the event '{updated.get('summary')}'."
    except Exception as e:
        return f"Couldn't edit the event: {e}"


def delete_calendar_event(query: str) -> str:
    """Deletes an existing upcoming calendar event matched by title, after
    asking you to confirm out loud first.

    Args:
        query: Text to search for in your upcoming events' titles, e.g. "dentist".
    """
    try:
        event = _find_upcoming_event(query)
        if not event:
            return f"Couldn't find an upcoming event matching '{query}'."

        if not voice.confirm(f"I found the event '{event.get('summary')}'. I want to delete it."):
            return "Deletion was not confirmed, so I skipped it."

        service = build("calendar", "v3", credentials=_get_credentials(), cache_discovery=False)
        service.events().delete(calendarId="primary", eventId=event["id"]).execute()
        dashboard_bridge.push_panel("Calendar", f"Deleted: {event.get('summary')}")
        return f"Deleted the event '{event.get('summary')}'."
    except Exception as e:
        return f"Couldn't delete the event: {e}"


# ---------------------------------------------------------------------------
# Gmail — read
# ---------------------------------------------------------------------------

def get_recent_emails(max_results: int = 5) -> str:
    """Returns your most recent unread Gmail messages (subject + sender), and
    refreshes the dashboard panel with them."""
    try:
        service = build("gmail", "v1", credentials=_get_credentials(), cache_discovery=False)
        result = (
            service.users()
            .messages()
            .list(userId="me", labelIds=["INBOX", "UNREAD"], maxResults=max_results)
            .execute()
        )
        messages = result.get("messages", [])
        if not messages:
            summary = "No unread emails."
        else:
            lines = []
            for m in messages:
                msg = (
                    service.users()
                    .messages()
                    .get(userId="me", id=m["id"], format="metadata", metadataHeaders=["From", "Subject"])
                    .execute()
                )
                headers = {h["name"]: h["value"] for h in msg["payload"]["headers"]}
                lines.append(f"{headers.get('Subject', '(no subject)')} — {headers.get('From', '')}")
            summary = "\n".join(lines)
    except Exception as e:
        summary = f"Couldn't fetch emails: {e}"

    dashboard_bridge.push_panel("Gmail", summary)
    return summary


def search_emails(query: str, max_results: int = 5) -> str:
    """Searches Gmail using Gmail's own search syntax and returns matching
    messages (subject + sender), and refreshes the dashboard panel with them.

    Args:
        query: Gmail search text, e.g. "from:timo", "subject:invoice",
            "timo" (matches subject/sender/body like typing in the Gmail
            search bar).
        max_results: Maximum number of matching messages to return.
    """
    try:
        service = build("gmail", "v1", credentials=_get_credentials(), cache_discovery=False)
        result = (
            service.users()
            .messages()
            .list(userId="me", q=query, maxResults=max_results)
            .execute()
        )
        messages = result.get("messages", [])
        if not messages:
            summary = f"No emails found matching '{query}'."
        else:
            lines = []
            for m in messages:
                msg = (
                    service.users()
                    .messages()
                    .get(userId="me", id=m["id"], format="metadata", metadataHeaders=["From", "Subject"])
                    .execute()
                )
                headers = {h["name"]: h["value"] for h in msg["payload"]["headers"]}
                lines.append(f"{headers.get('Subject', '(no subject)')} — {headers.get('From', '')}")
            summary = "\n".join(lines)
    except Exception as e:
        summary = f"Couldn't search emails: {e}"

    dashboard_bridge.push_panel("Gmail", summary)
    return summary


# ---------------------------------------------------------------------------
# Gmail — write
# ---------------------------------------------------------------------------

def compose_email(to: str, subject: str, body: str) -> str:
    """Confirms the exact email, then creates and sends its Gmail draft.

    Denial has no Gmail side effect: no draft exists until the user approves.

    Args:
        to: Recipient email address.
        subject: Subject line.
        body: The email body text.
    """
    if not voice.confirm(
        f"Create and send an email to {to} with the subject '{subject}'?"
    ):
        return "Email was not confirmed, so I didn't create a draft or send anything."

    try:
        service = build("gmail", "v1", credentials=_get_credentials(), cache_discovery=False)

        message = EmailMessage()
        message.set_content(body)
        message["To"] = to
        message["Subject"] = subject
        encoded = base64.urlsafe_b64encode(message.as_bytes()).decode()

        draft = service.users().drafts().create(
            userId="me", body={"message": {"raw": encoded}}
        ).execute()

        service.users().drafts().send(userId="me", body={"id": draft["id"]}).execute()
        dashboard_bridge.push_panel("Gmail", f"Sent: {subject} (to {to})")
        return f"Sent the email to {to}."
    except Exception as e:
        return f"Couldn't send the email: {e}"


def delete_email(query: str) -> str:
    """Finds the most recent email matching a Gmail search query and moves it
    to Trash, after asking you to confirm out loud first. This is reversible —
    Gmail keeps trashed mail for 30 days before it's permanently gone, so
    nothing is deleted forever right away.

    Args:
        query: Gmail search text to find the email, e.g. "from:timo" or
            "timo" (matches subject/sender/body like the Gmail search bar).
    """
    try:
        service = build("gmail", "v1", credentials=_get_credentials(), cache_discovery=False)
        result = (
            service.users()
            .messages()
            .list(userId="me", q=query, maxResults=1)
            .execute()
        )
        messages = result.get("messages", [])
        if not messages:
            return f"Couldn't find an email matching '{query}'."

        msg_id = messages[0]["id"]
        msg = (
            service.users()
            .messages()
            .get(userId="me", id=msg_id, format="metadata", metadataHeaders=["From", "Subject"])
            .execute()
        )
        headers = {h["name"]: h["value"] for h in msg["payload"]["headers"]}
        subject = headers.get("Subject", "(no subject)")
        sender = headers.get("From", "")

        if not voice.confirm(f"I found an email '{subject}' from {sender}. I want to move it to Trash."):
            return "Deletion was not confirmed, so I left it alone."

        service.users().messages().trash(userId="me", id=msg_id).execute()
        dashboard_bridge.push_panel("Gmail", f"Moved to Trash: {subject}")
        return f"Moved '{subject}' to Trash. It'll stay recoverable there for 30 days."
    except Exception as e:
        return f"Couldn't delete that email: {e}"
