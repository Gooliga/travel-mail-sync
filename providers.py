import base64
from pathlib import Path
from typing import Any

import httpx
import msal
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from parsers import html_to_clean_text

GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
MS_SCOPES = ["Mail.Read"]

TRAVEL_QUERY_GMAIL = (
    "subject:(flight OR booking OR confirmation OR boarding OR hotel OR "
    "lennupilet OR broneering OR reservation) newer_than:90d"
)


def _extract_gmail_body(payload: dict[str, Any]) -> str:
    if payload.get("body", {}).get("data"):
        data = payload["body"]["data"]
        return base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")

    parts = payload.get("parts", [])
    text_plain = ""
    text_html = ""
    for part in parts:
        mime = part.get("mimeType", "")
        if mime == "text/plain" and part.get("body", {}).get("data"):
            text_plain += base64.urlsafe_b64decode(
                part["body"]["data"]
            ).decode("utf-8", errors="ignore")
        elif mime == "text/html" and part.get("body", {}).get("data"):
            text_html += base64.urlsafe_b64decode(
                part["body"]["data"]
            ).decode("utf-8", errors="ignore")
        elif part.get("parts"):
            nested = _extract_gmail_body(part)
            if nested:
                text_plain += "\n" + nested

    return html_to_clean_text(text_plain or text_html)


def fetch_gmail_candidates(
    credentials_file: str,
    token_file: str,
    max_results: int = 20,
) -> list[dict[str, str]]:
    creds = None
    if Path(token_file).exists():
        creds = Credentials.from_authorized_user_file(token_file, GMAIL_SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                credentials_file, GMAIL_SCOPES
            )
            creds = flow.run_local_server(port=0)
        Path(token_file).write_text(creds.to_json(), encoding="utf-8")

    service = build("gmail", "v1", credentials=creds)
    res = (
        service.users()
        .messages()
        .list(userId="me", q=TRAVEL_QUERY_GMAIL, maxResults=max_results)
        .execute()
    )
    messages = res.get("messages", [])
    items = []

    for m in messages:
        msg = (
            service.users()
            .messages()
            .get(userId="me", id=m["id"], format="full")
            .execute()
        )
        headers = {
            h["name"].lower(): h["value"]
            for h in msg.get("payload", {}).get("headers", [])
        }
        body = _extract_gmail_body(msg.get("payload", {}))
        items.append(
            {
                "provider": "gmail",
                "message_id": m["id"],
                "subject": headers.get("subject", "(Teema puudub)"),
                "received_at": headers.get("date", ""),
                "body": body,
            }
        )
    return items


def _get_ms_access_token(
    client_id: str, tenant_id: str, cache_file: str
) -> str:
    cache = msal.SerializableTokenCache()
    cache_path = Path(cache_file)
    if cache_path.exists():
        cache.deserialize(cache_path.read_text(encoding="utf-8"))

    authority = f"https://login.microsoftonline.com/{tenant_id}"
    app = msal.PublicClientApplication(
        client_id=client_id, authority=authority, token_cache=cache
    )

    accounts = app.get_accounts()
    result = None
    if accounts:
        result = app.acquire_token_silent(MS_SCOPES, account=accounts[0])

    if not result:
        flow = app.initiate_device_flow(scopes=MS_SCOPES)
        if "user_code" not in flow:
            raise RuntimeError(f"Device flow ebaõnnestus: {flow}")
        print(flow["message"])
        result = app.acquire_token_by_device_flow(flow)

    if cache.has_state_changed:
        cache_path.write_text(cache.serialize(), encoding="utf-8")

    if "access_token" not in result:
        raise RuntimeError(f"Microsoft Graph token puudub: {result}")
    return result["access_token"]


async def fetch_office365_candidates(
    client_id: str,
    tenant_id: str,
    cache_file: str,
    max_results: int = 20,
) -> list[dict[str, str]]:
    token = _get_ms_access_token(client_id, tenant_id, cache_file)
    headers = {
        "Authorization": f"Bearer {token}",
        "ConsistencyLevel": "eventual",
    }
    params = {
        "$search": '"flight OR booking OR confirmation OR boarding OR hotel OR lennupilet OR broneering"',
        "$top": str(max_results),
        "$select": "id,subject,receivedDateTime,body",
    }
    url = "https://graph.microsoft.com/v1.0/me/messages"

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers=headers, params=params)
        resp.raise_for_status()
        data = resp.json()

    items = []
    for msg in data.get("value", []):
        raw_body = msg.get("body", {}).get("content", "")
        items.append(
            {
                "provider": "office365",
                "message_id": msg["id"],
                "subject": msg.get("subject", "(Teema puudub)"),
                "received_at": msg.get("receivedDateTime", ""),
                "body": html_to_clean_text(raw_body),
            }
        )
    return items