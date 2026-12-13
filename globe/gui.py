"""Serve Globe's local conversation and timetable APIs."""

import argparse
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from uuid import UUID

import uvicorn
from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .database import DEFAULT_DATABASE
from .greeting import Intent
from .ollama import OllamaError
from .prompt_agent import PromptAgent
from .request_agent import RequestError
from .search_api import search_router
from .timetable_api import TimetableAPI


logger = logging.getLogger(__name__)


class ChatMessage(BaseModel):
    conversation_id: UUID
    message: str = Field(min_length=1, max_length=4000)


class ChatReply(BaseModel):
    intent: Intent
    reply: str | None
    trip: dict | None
    run_id: str | None
    request: dict | None


@dataclass
class Conversation:
    agent: PromptAgent
    lock: Lock = field(default_factory=Lock)


def create_app(runs_directory: Path = Path("runs"), database_path: Path = DEFAULT_DATABASE) -> FastAPI:
    app = FastAPI(title="Globe", docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    timetable = TimetableAPI(database_path)
    app.include_router(timetable.router)
    app.include_router(search_router(runs_directory, timetable))
    conversations: dict[UUID, Conversation] = {}
    conversations_lock = Lock()

    @app.post("/api/chat", response_model=ChatReply)
    def chat(payload: ChatMessage) -> ChatReply:
        """Send a traveler message. Reuse its conversation ID when answering a question."""
        message = payload.message
        if not message.strip():
            raise HTTPException(422, "Enter a message for Globe.")

        with conversations_lock:
            if payload.conversation_id not in conversations:
                conversations[payload.conversation_id] = Conversation(
                    PromptAgent(runs_directory, build_request=True)
                )
            conversation = conversations[payload.conversation_id]

        with conversation.lock:
            try:
                result = conversation.agent.handle_prompt(message)
                trip = None
                request = None
                if result.structured_request_path is not None and result.request_path is not None:
                    trip = json.loads(result.request_path.read_text(encoding="utf-8"))
                    request = json.loads(result.structured_request_path.read_text(encoding="utf-8"))
            except OllamaError as error:
                raise HTTPException(503, str(error)) from error
            except RequestError as error:
                raise HTTPException(422, str(error)) from error
            except (OSError, ValueError) as error:
                logger.exception("Could not complete the Globe request.")
                raise HTTPException(500, "Globe could not save or read the trip request.") from error
        return ChatReply(
            intent=result.intent, reply=result.reply, trip=trip, run_id=result.run_id, request=request,
        )

    @app.delete("/api/conversations/{conversation_id}", status_code=204)
    def clear_conversation(conversation_id: UUID) -> Response:
        """Clear pending trip details from memory."""
        with conversations_lock:
            conversations.pop(conversation_id, None)
        return Response(status_code=204)

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Globe's local trip planner API.")
    parser.add_argument("--port", type=int, default=8000, help="Local port for the API.")
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"), help="Search records directory.")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE, help="Existing SQLite timetable file.")
    args = parser.parse_args()
    uvicorn.run(create_app(args.runs_dir, args.database), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
