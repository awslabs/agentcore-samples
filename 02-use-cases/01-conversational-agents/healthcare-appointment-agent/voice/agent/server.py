"""FastAPI server for the healthcare voice agent on AgentCore Runtime (/ping, /invocations, /ws).

Adapted from 01-features/.../03-bidirectional-streaming/02-strands-ws/websocket/server.py.

Authentication happens before traffic reaches this container: the Runtime's customJWTAuthorizer
validates the caller's Cognito access token. With `Authorization` in the runtime's
requestHeaderAllowlist the same token is forwarded here, and the agent passes it on to the Gateway.
Browsers cannot set headers on a WebSocket, so they send the token as the subprotocol
`base64UrlBearerAuthorization.<base64url token>` plus the sentinel `base64UrlBearerAuthorization`;
the sentinel must be echoed back or the browser drops the connection.
"""

import base64
import json
import logging
import os
import time

import uvicorn
from agent import handle_websocket_session
from fastapi import FastAPI, WebSocket
from fastapi.responses import JSONResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)
SUBPROTOCOL = "base64UrlBearerAuthorization"

# ---------------------------------------------------------------------------
# Large-event splitting (unchanged from the reference sample)
# ---------------------------------------------------------------------------
MAX_WS_MESSAGE_SIZE = 10000


def split_large_event(event_dict, max_size=MAX_WS_MESSAGE_SIZE):
    """Split a large event into smaller chunks by dividing the audio field.

    For audio events, ensures splits occur at base64 boundaries to avoid
    corruption.  Returns a list of event dicts to send.
    """
    event_json = json.dumps(event_dict)
    if len(event_json.encode("utf-8")) <= max_size:
        return [event_dict]
    if "audio" not in event_dict or not isinstance(event_dict["audio"], str):
        return [event_dict]

    audio_content = event_dict["audio"]
    template = {k: v for k, v in event_dict.items() if k != "audio"}
    template["audio"] = ""
    overhead = len(json.dumps(template).encode("utf-8"))
    # Align to 4-char boundaries for valid base64 (4 base64 chars = 3 bytes)
    max_content_size = ((max_size - overhead - 100) // 4) * 4
    if max_content_size <= 0:
        return [event_dict]

    chunks = []
    for i in range(0, len(audio_content), max_content_size):
        chunk_audio = audio_content[i : i + max_content_size]
        remainder = len(chunk_audio) % 4
        if remainder != 0:
            chunk_audio += "=" * (4 - remainder)
        chunk_event = {k: v for k, v in event_dict.items() if k != "audio"}
        chunk_event["audio"] = chunk_audio
        chunks.append(chunk_event)
    return chunks


def bearer_from(websocket: WebSocket) -> tuple[str, bool]:
    """(token, offered_subprotocol). Prefers the forwarded Authorization header."""
    offered = [p.strip() for p in websocket.headers.get("sec-websocket-protocol", "").split(",") if p.strip()]
    header = websocket.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip(), SUBPROTOCOL in offered
    for proto in offered:
        if proto.startswith(SUBPROTOCOL + "."):
            encoded = proto[len(SUBPROTOCOL) + 1 :]
            try:
                return base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode(), True
            except ValueError:
                break
    return "", SUBPROTOCOL in offered


app = FastAPI(title="Healthcare voice agent")


@app.get("/ping")
async def ping():
    """Health check endpoint required by AgentCore Runtime."""
    return JSONResponse({"status": "Healthy", "time_of_last_update": int(time.time())})


@app.post("/invocations")
async def invocations(request: dict):
    """This agent is WebSocket-first; explain how to connect."""
    return JSONResponse(
        {
            "message": "This agent requires a WebSocket connection for bidirectional audio streaming.",
            "websocket_endpoint": "/ws",
            "config_event_format": {"type": "config", "voice": "tiffany", "input_sample_rate": 16000},
        }
    )


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    token, offered = bearer_from(websocket)
    await websocket.accept(subprotocol=SUBPROTOCOL if offered else None)
    if not token:
        # Only reachable when running locally without the Runtime authorizer in front.
        await websocket.send_json({"type": "error", "message": "Missing bearer token"})
        await websocket.close(code=1008)
        return
    logger.info(
        "WebSocket connected (auth via %s)", "header" if websocket.headers.get("authorization") else "subprotocol"
    )

    async def chunked_send_json(event_dict):
        """Send output events, splitting large audio payloads into smaller chunks."""
        for chunk in split_large_event(event_dict):
            await websocket.send_json(chunk)

    await handle_websocket_session(websocket, token, send_output=chunked_send_json)


if __name__ == "__main__":
    host = os.getenv("HOST", "0.0.0.0")  # nosec B104 - container listens on all interfaces for the Runtime
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host=host, port=port)
