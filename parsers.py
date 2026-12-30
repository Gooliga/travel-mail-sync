import json
from datetime import datetime, timedelta
from typing import Literal, Optional

import httpx
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field


class FlightDetails(BaseModel):
    airline: Optional[str] = None
    flight_number: Optional[str] = None
    departure_airport: Optional[str] = None
    arrival_airport: Optional[str] = None
    departure_time: Optional[str] = Field(
        default=None, description="ISO 8601 format if known"
    )
    arrival_time: Optional[str] = Field(
        default=None, description="ISO 8601 format if known"
    )
    checkin_opens_hours_before: int = 24


class HotelDetails(BaseModel):
    hotel_name: Optional[str] = None
    address: Optional[str] = None
    check_in_date: Optional[str] = Field(
        default=None, description="YYYY-MM-DD or ISO 8601"
    )
    check_out_date: Optional[str] = Field(
        default=None, description="YYYY-MM-DD or ISO 8601"
    )
    check_in_time: Optional[str] = Field(default="15:00")


class ParsedBooking(BaseModel):
    is_travel_booking: bool
    booking_type: Literal["flight", "hotel", "car", "train", "other"] = "other"
    confirmation_code: Optional[str] = None
    title: str = "Reisibroneering"
    destination_city: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    checkin_reminder_at: Optional[str] = None
    flight: Optional[FlightDetails] = None
    hotel: Optional[HotelDetails] = None
    notes: Optional[str] = None


def html_to_clean_text(html_or_text: str, max_chars: int = 10000) -> str:
    soup = BeautifulSoup(html_or_text, "html.parser")
    for tag in soup(["script", "style", "head", "noscript"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    cleaned = "\n".join(lines)
    return cleaned[:max_chars]


def _compute_checkin_reminder(booking: ParsedBooking) -> Optional[str]:
    if booking.checkin_reminder_at:
        return booking.checkin_reminder_at
    if not booking.start_time:
        return None
    try:
        dt = datetime.fromisoformat(booking.start_time.replace("Z", "+00:00"))
    except ValueError:
        return None

    if booking.booking_type == "flight":
        hours = (
            booking.flight.checkin_opens_hours_before
            if booking.flight
            else 24
        )
        return (dt - timedelta(hours=hours)).isoformat()
    if booking.booking_type == "hotel":
        return (dt - timedelta(hours=5)).isoformat()
    return None


async def parse_email_with_llm(
    subject: str,
    body_text: str,
    llm_base_url: str,
    llm_api_key: str,
    llm_model: str,
) -> ParsedBooking:
    system_prompt = (
        "Oled täpne reisibroneeringute parser. Analüüsi e-kirja ja tagasta AINULT "
        "kehtiv JSON-objekt vastavalt järgmisele struktuurile:\n"
        "{\n"
        '  "is_travel_booking": true/false,\n'
        '  "booking_type": "flight" | "hotel" | "car" | "train" | "other",\n'
        '  "confirmation_code": "PNR või broneeringu number või null",\n'
        '  "title": "Lühike pealkiri (nt Tallinn -> München BT362)",\n'
        '  "destination_city": "Sihtlinn või null",\n'
        '  "start_time": "ISO 8601 algusaeg või null",\n'
        '  "end_time": "ISO 8601 lõppaeg või null",\n'
        '  "flight": { "airline": null, "flight_number": null, "departure_airport": null, "arrival_airport": null, "departure_time": null, "arrival_time": null, "checkin_opens_hours_before": 24 },\n'
        '  "hotel": { "hotel_name": null, "address": null, "check_in_date": null, "check_out_date": null, "check_in_time": "15:00" },\n'
        '  "notes": "Oluline lisainfo või null"\n'
        "}\n"
        "Kui kiri EI OLE konkreetne reisibroneering (nt uudiskiri, reklaam), määra is_travel_booking=false."
    )

    user_prompt = f"Teema: {subject}\n\nSisu:\n{body_text}"

    payload = {
        "model": llm_model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }

    headers = {"Authorization": f"Bearer {llm_api_key}"}
    url = f"{llm_base_url.rstrip('/')}/chat/completions"

    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]

    parsed = ParsedBooking.model_validate(json.loads(content))
    parsed.checkin_reminder_at = _compute_checkin_reminder(parsed)
    return parsed