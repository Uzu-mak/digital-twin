
import hmac
import logging
import os
import re
from pathlib import Path
from typing import Literal, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from openai import OpenAI
from openai.types.chat import ChatCompletionMessageParam
from pydantic import BaseModel, Field, field_validator, model_validator

BASE_DIR = Path(__file__).resolve().parent

# Load backend environment variables.
load_dotenv(BASE_DIR / ".env", override=True)

# Support running from the backend directory or as a package.
if __package__:
    from .chat_stream import SSE_HEADERS, stream_chat_events
    from .context import prompt as profile_prompt
    from .github_catalog import GitHubSyncError, public_directory
    from .journal import (
        GOAL_STATUSES,
        MAX_ENTRIES,
        PAPER_STATUSES,
        create_journal_store,
        new_entry_id,
        ordered,
        utc_now,
    )
    from .retrieval import build_grounded_messages
    from .session_store import create_session_store
    from .storage import (
        ChatMessage,
        SessionConflictError,
        validate_session_id,
    )
else:
    from chat_stream import SSE_HEADERS, stream_chat_events
    from context import prompt as profile_prompt
    from github_catalog import GitHubSyncError, public_directory
    from journal import (
        GOAL_STATUSES,
        MAX_ENTRIES,
        PAPER_STATUSES,
        create_journal_store,
        new_entry_id,
        ordered,
        utc_now,
    )
    from retrieval import build_grounded_messages
    from session_store import create_session_store
    from storage import (
        ChatMessage,
        SessionConflictError,
        validate_session_id,
    )

logger = logging.getLogger(__name__)

app = FastAPI(title="Twin AI Digital Twin API")

# --------------------------------------------------
# CORS
# --------------------------------------------------

origins = list(
    dict.fromkeys(
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:3000,http://127.0.0.1:3000",
        ).split(",")
        if origin.strip()
    )
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)

# --------------------------------------------------
# OpenAI client
# --------------------------------------------------

client = OpenAI(
    timeout=30.0,
    max_retries=2,
)

# --------------------------------------------------
# Session storage
# --------------------------------------------------

# Default to local storage during development.
# Future AWS deployment can use S3.
os.environ.setdefault("USE_S3", "false")

os.environ.setdefault(
    "MEMORY_DIR",
    str(BASE_DIR.parent / "memory"),
)

session_store = create_session_store()

# Existing professional profile.
PERSONALITY = profile_prompt()

# --------------------------------------------------
# Request / response models
# --------------------------------------------------

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: Optional[str] = None


class ChatResponse(BaseModel):
    response: str
    session_id: str


# --------------------------------------------------
# API endpoints
# --------------------------------------------------

@app.get("/")
async def root():
    return {
        "message": "AI Digital Twin API with Memory",
        "storage": "S3" if os.getenv(
            "USE_S3", "false"
        ).lower() == "true" else "local",
    }


@app.get("/health")
async def health_check():
    return {"status": "healthy"}


# Browsers may reuse the directory for a minute; Vercel's CDN for five,
# serving a stale copy while it refreshes. Syncs run every few hours, so
# new repositories appear within minutes of a sync with no redeploy.
PROJECTS_CACHE_CONTROL = (
    "public, max-age=60, s-maxage=300, stale-while-revalidate=600"
)


@app.get("/projects")
def projects(response: Response):
    try:
        directory = public_directory()
    except GitHubSyncError:
        logger.exception("Project catalog unavailable")

        raise HTTPException(
            status_code=503,
            detail="The project catalog is temporarily unavailable.",
            headers={"Cache-Control": "no-store"},
        )

    response.headers["Cache-Control"] = PROJECTS_CACHE_CONTROL
    return directory


# --------------------------------------------------
# Reading list and goals
# --------------------------------------------------

# Anyone can read the list; only the holder of TWIN_ADMIN_TOKEN can change it.
# With no token configured (or one too short to be safe), editing is off.
MIN_ADMIN_TOKEN_LENGTH = 24
DATE_PATTERN = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?$")
JOURNAL_CACHE_CONTROL = "public, max-age=30, s-maxage=60, stale-while-revalidate=300"


def _require_admin(authorization: Optional[str]) -> None:
    expected = os.getenv("TWIN_ADMIN_TOKEN", "")
    if len(expected) < MIN_ADMIN_TOKEN_LENGTH:
        raise HTTPException(
            status_code=503,
            detail="Editing is not enabled. Set TWIN_ADMIN_TOKEN (24+ characters) on the API.",
        )
    supplied = ""
    if authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(
            status_code=401,
            detail="Wrong or missing admin key.",
            headers={"WWW-Authenticate": "Bearer"},
        )


class JournalEntryIn(BaseModel):
    kind: Literal["paper", "goal"]
    title: str = Field(min_length=1, max_length=300)
    status: Optional[str] = None
    authors: Optional[str] = Field(default=None, max_length=300)
    year: Optional[int] = Field(default=None, ge=1900, le=2100)
    url: Optional[str] = Field(default=None, max_length=500)
    date: Optional[str] = Field(default=None, max_length=10)
    note: Optional[str] = Field(default=None, max_length=2000)
    tags: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("title", "authors", "note", "url", "date", mode="before")
    @classmethod
    def _strip(cls, value):
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("url")
    @classmethod
    def _http_only(cls, value):
        if value and not re.match(r"^https?://[^\s]+$", value, re.I):
            raise ValueError("Link must start with http:// or https://")
        return value

    @field_validator("date")
    @classmethod
    def _date(cls, value):
        if value and not DATE_PATTERN.match(value):
            raise ValueError("Date must look like 2026, 2026-11 or 2026-11-03")
        return value

    @field_validator("tags")
    @classmethod
    def _tags(cls, value):
        tags = []
        for tag in value:
            tag = str(tag).strip()[:40]
            if tag and tag.lower() not in {t.lower() for t in tags}:
                tags.append(tag)
        return tags

    @model_validator(mode="after")
    def _status_for_kind(self):
        allowed = PAPER_STATUSES if self.kind == "paper" else GOAL_STATUSES
        if self.status is None:
            self.status = allowed[0]
        elif self.status not in allowed:
            raise ValueError(f"Status for a {self.kind} must be one of: {', '.join(allowed)}")
        if self.kind == "goal":
            # Authors and year only describe papers.
            self.authors = None
            self.year = None
        return self


def _journal_store():
    return create_journal_store()


def _load_journal(store) -> list[dict]:
    try:
        return store.load()
    except Exception:
        logger.exception("Journal unavailable")
        raise HTTPException(
            status_code=503,
            detail="The reading list is temporarily unavailable.",
            headers={"Cache-Control": "no-store"},
        )


@app.get("/journal")
def journal(response: Response):
    entries = _load_journal(_journal_store())
    response.headers["Cache-Control"] = JOURNAL_CACHE_CONTROL
    return ordered(entries)


@app.post("/journal/verify")
def journal_verify(authorization: Optional[str] = Header(default=None)):
    _require_admin(authorization)
    return {"ok": True}


@app.post("/journal", status_code=201)
def journal_create(entry: JournalEntryIn, authorization: Optional[str] = Header(default=None)):
    _require_admin(authorization)
    store = _journal_store()
    entries = _load_journal(store)
    if len(entries) >= MAX_ENTRIES:
        raise HTTPException(status_code=409, detail=f"The list is full ({MAX_ENTRIES} entries). Remove some first.")
    now = utc_now()
    record = {"id": new_entry_id(), **entry.model_dump(), "created_at": now, "updated_at": now}
    store.save(entries + [record])
    return record


@app.put("/journal/{entry_id}")
def journal_update(entry_id: str, entry: JournalEntryIn, authorization: Optional[str] = Header(default=None)):
    _require_admin(authorization)
    store = _journal_store()
    entries = _load_journal(store)
    for index, existing in enumerate(entries):
        if existing.get("id") == entry_id:
            record = {**existing, **entry.model_dump(), "id": entry_id, "updated_at": utc_now()}
            entries[index] = record
            store.save(entries)
            return record
    raise HTTPException(status_code=404, detail="Entry not found")


@app.delete("/journal/{entry_id}", status_code=204)
def journal_delete(entry_id: str, authorization: Optional[str] = Header(default=None)):
    _require_admin(authorization)
    store = _journal_store()
    entries = _load_journal(store)
    remaining = [e for e in entries if e.get("id") != entry_id]
    if len(remaining) == len(entries):
        raise HTTPException(status_code=404, detail="Entry not found")
    store.save(remaining)
    return Response(status_code=204)


def _load_or_create_session(session_id: Optional[str]):
    """Return the visitor's session, or raise the HTTP error the client expects."""
    if session_id is None:
        return session_store.create()

    try:
        validate_session_id(session_id)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid session ID",
        )

    session = session_store.load(session_id)

    if session is None:
        raise HTTPException(
            status_code=404,
            detail="Session not found or expired",
        )

    return session


def _build_chat_messages(
    session,
    message: str,
) -> list[ChatCompletionMessageParam]:
    """Grounded system prompt + bounded history + the current question."""
    messages: list[ChatCompletionMessageParam] = build_grounded_messages(
        PERSONALITY,
        message,
    )

    # The retrieval builder may already include
    # the current user question. Remove that copy
    # before reconstructing conversation history.
    if (
        messages
        and messages[-1].get("role") == "user"
        and messages[-1].get("content") == message
    ):
        messages.pop()

    # Add bounded conversation history.
    for item in session.messages[-40:]:
        if item.role in ("user", "assistant"):
            messages.append(
                {
                    "role": item.role,
                    "content": item.content,
                }
            )

    # Append the current question exactly once.
    messages.append(
        {
            "role": "user",
            "content": message,
        }
    )

    return messages


def _save_exchange(session, message: str, reply: str) -> None:
    session.messages.extend(
        [
            ChatMessage(role="user", content=message),
            ChatMessage(role="assistant", content=reply),
        ]
    )

    # Persist session through the selected adapter.
    session_store.save(session)


def _model_name() -> str:
    return os.getenv("OPENAI_MODEL", "gpt-4o-mini")


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest):
    try:
        # 1. Create or load a conversation session.
        session = _load_or_create_session(request.session_id)

        # 2-3. Grounded prompt plus bounded history.
        messages = _build_chat_messages(session, request.message)

        # 4. Generate the AI response.
        response = client.chat.completions.create(
            model=_model_name(),
            messages=messages,
        )

        assistant_response = (
            response.choices[0].message.content
        )

        if not assistant_response:
            raise HTTPException(
                status_code=502,
                detail="The AI service returned no text response.",
            )

        # 5-6. Update and persist conversation history.
        _save_exchange(session, request.message, assistant_response)

        return ChatResponse(
            response=assistant_response,
            session_id=session.session_id,
        )

    except SessionConflictError:
        raise HTTPException(
            status_code=409,
            detail=(
                "Conversation was updated concurrently. "
                "Please retry."
            ),
        )

    except HTTPException:
        raise

    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired session",
        )

    except Exception:
        logger.exception("Chat request failed")

        raise HTTPException(
            status_code=500,
            detail="An internal error occurred.",
        )


@app.post("/chat/stream")
def chat_stream(request: ChatRequest):
    """Same request as /chat, but the reply arrives as server-sent events.

    Session and validation errors are returned as normal HTTP errors before
    streaming starts, so clients handle them exactly as they do for /chat.
    See chat_stream.py for the event protocol.
    """
    try:
        session = _load_or_create_session(request.session_id)
        messages = _build_chat_messages(session, request.message)

    except HTTPException:
        raise

    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired session",
        )

    except Exception:
        logger.exception("Chat stream setup failed")

        raise HTTPException(
            status_code=500,
            detail="An internal error occurred.",
        )

    def open_stream():
        return client.chat.completions.create(
            model=_model_name(),
            messages=messages,
            stream=True,
        )

    events = stream_chat_events(
        session_id=session.session_id,
        open_stream=open_stream,
        on_complete=lambda reply: _save_exchange(
            session,
            request.message,
            reply,
        ),
    )

    return StreamingResponse(
        events,
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
    )
