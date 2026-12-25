from fastapi import APIRouter, Request
from pydantic import BaseModel, SecretStr


class StartRequest(BaseModel):
    awb: str
    tms_api_key: SecretStr


class MessageRequest(BaseModel):
    text: str


router = APIRouter(prefix="/api/eval/conversations")


def messages(texts):
    return [{"text": text} for text in texts]


@router.post("")
def start(body: StartRequest, request: Request):
    token, replies = request.app.state.agent.start_conversation(body.awb, body.tms_api_key.get_secret_value())
    return {"conversation_id": token, "messages": messages(replies)}


@router.post("/{id}/messages")
def reply(id: str, body: MessageRequest, request: Request):
    return {"messages": messages(request.app.state.agent.handle_message(id, body.text))}
