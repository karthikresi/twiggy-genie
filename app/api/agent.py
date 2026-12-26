import json
from typing import AsyncIterator

from fastapi import APIRouter, Depends, Header
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.dependencies import get_current_user
from app.agent.service import handle_message
from app.models.auth import User

router = APIRouter(prefix="/api", tags=["agent"])


class ChatRequest(BaseModel):
    message: str


@router.post("/chat")
async def chat(
    payload: ChatRequest,
    user: User = Depends(get_current_user),
    authorization: str = Header(...),
):
    _, _, token = authorization.partition(" ")

    return StreamingResponse(
        chat_stream(
            token,
            payload.message,
            {"city": user.city, "diet": user.diet, "budget": user.budget},
        ),
        media_type="application/x-ndjson",
    )


async def chat_stream(token: str, message: str, profile: dict) -> AsyncIterator[bytes]:
    yield (json.dumps({"type": "status", "status": "thinking"}) + "\n").encode()
    try:
        result = await handle_message(token, message, profile)
    except Exception as exc:
        yield (json.dumps({"type": "error", "message": str(exc)}) + "\n").encode()
        return
    for tool in result.get("tool_calls", []):
        yield (json.dumps({"type": "tool", "tool": tool}) + "\n").encode()
    yield (json.dumps({"type": "message", "message": result}) + "\n").encode()
