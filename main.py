from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic_settings import BaseSettings

from db import (
    init_db,
    is_email_processed,
    list_bookings,
    mark_email_processed,
    save_booking,
)
from parsers import parse_email_with_llm
from providers import fetch_gmail_candidates, fetch_office365_candidates


class Settings(BaseSettings):
    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = "ollama"
    llm_model: str = "qwen2.5:14b"
    db_path: str = "travel_bookings.db"

    gmail_credentials_file: str = "credentials.json"
    gmail_token_file: str = "gmail_token.json"

    ms_client_id: str = ""
    ms_tenant_id: str = "common"
    ms_token_cache_file: str = "ms_token_cache.bin"

    class Config:
        env_file = ".env"


settings = Settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db(settings.db_path)
    yield


app = FastAPI(title="Travel Mail Sync API", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/bookings")
async def get_bookings():
    return {"bookings": list_bookings(settings.db_path)}


@app.post("/sync/{provider}")
async def sync_provider(
    provider: Literal["gmail", "office365", "all"], max_results: int = 15
):
    candidates = []
    try:
        if provider in ("gmail", "all"):
            candidates.extend(
                fetch_gmail_candidates(
                    settings.gmail_credentials_file,
                    settings.gmail_token_file,
                    max_results=max_results,
                )
            )
        if provider in ("office365", "all"):
            if not settings.ms_client_id:
                raise HTTPException(
                    status_code=400, detail="MS_CLIENT_ID on .env failis määramata."
                )
            candidates.extend(
                await fetch_office365_candidates(
                    settings.ms_client_id,
                    settings.ms_tenant_id,
                    settings.ms_token_cache_file,
                    max_results=max_results,
                )
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    processed_count = 0
    saved_bookings = []

    for item in candidates:
        if is_email_processed(settings.db_path, item["provider"], item["message_id"]):
            continue

        parsed = await parse_email_with_llm(
            subject=item["subject"],
            body_text=item["body"],
            llm_base_url=settings.llm_base_url,
            llm_api_key=settings.llm_api_key,
            llm_model=settings.llm_model,
        )
        mark_email_processed(
            settings.db_path,
            item["provider"],
            item["message_id"],
            item["subject"],
            item["received_at"],
            parsed.is_travel_booking,
        )
        processed_count += 1

        if parsed.is_travel_booking:
            booking_dict = parsed.model_dump()
            save_booking(
                settings.db_path,
                item["provider"],
                item["message_id"],
                booking_dict,
            )
            saved_bookings.append(booking_dict)

    return {
        "scanned": len(candidates),
        "newly_processed": processed_count,
        "new_bookings_found": len(saved_bookings),
        "new_bookings": saved_bookings,
    }