import json
import sqlite3
from pathlib import Path
from typing import Any


def init_db(db_path: str) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS processed_emails (
                provider TEXT NOT NULL,
                message_id TEXT NOT NULL,
                subject TEXT,
                received_at TEXT,
                is_booking INTEGER NOT NULL,
                PRIMARY KEY (provider, message_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                message_id TEXT NOT NULL,
                booking_type TEXT NOT NULL,
                confirmation_code TEXT,
                title TEXT NOT NULL,
                start_time TEXT,
                end_time TEXT,
                checkin_reminder_at TEXT,
                raw_json TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (provider, message_id, booking_type, confirmation_code)
            )
            """
        )
        conn.commit()


def is_email_processed(db_path: str, provider: str, message_id: str) -> bool:
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            "SELECT 1 FROM processed_emails WHERE provider = ? AND message_id = ?",
            (provider, message_id),
        )
        return cur.fetchone() is not None


def mark_email_processed(
    db_path: str,
    provider: str,
    message_id: str,
    subject: str,
    received_at: str,
    is_booking: bool,
) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO processed_emails
            (provider, message_id, subject, received_at, is_booking)
            VALUES (?, ?, ?, ?, ?)
            """,
            (provider, message_id, subject, received_at, int(is_booking)),
        )
        conn.commit()


def save_booking(
    db_path: str,
    provider: str,
    message_id: str,
    booking: dict[str, Any],
) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO bookings
            (provider, message_id, booking_type, confirmation_code, title,
             start_time, end_time, checkin_reminder_at, raw_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                provider,
                message_id,
                booking.get("booking_type", "other"),
                booking.get("confirmation_code"),
                booking.get("title", "Teadmata broneering"),
                booking.get("start_time"),
                booking.get("end_time"),
                booking.get("checkin_reminder_at"),
                json.dumps(booking, ensure_ascii=False),
            ),
        )
        conn.commit()


def list_bookings(db_path: str) -> list[dict[str, Any]]:
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM bookings ORDER BY COALESCE(start_time, created_at) ASC"
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["data"] = json.loads(item.pop("raw_json"))
        result.append(item)
    return result