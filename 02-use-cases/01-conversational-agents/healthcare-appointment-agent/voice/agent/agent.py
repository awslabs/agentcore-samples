"""Healthcare voice agent: browser PCM <-> Strands BidiAgent (Nova 2 Sonic) <-> AgentCore Gateway tools.

Adapted from 01-features/.../03-bidirectional-streaming/02-strands-ws/websocket/agent.py.

Per WebSocket session:
  * the caller's own access token (validated by the Runtime's JWT authorizer) is forwarded to
    the Gateway as the MCP bearer, so the Gateway and its Dogwood policies see the real user;
  * a fresh Dogwood policy session id is sent on every MCP request and rotated if the Gateway
    answers HTTP 409 (session invalidated because the policies changed);
  * the system prompt is built server-side from the token claims (the client cannot override it).
Logs carry tool names, decisions and statuses only, never tool payloads (PHI).
"""

import base64
import json
import logging
import os
import re
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from fastapi import WebSocket, WebSocketDisconnect
from strands.bidi.agent import BidiAgent
from strands.bidi.models.bedrock import BedrockNovaSonicModel
from strands.bidi.types.media import AudioDelta
from strands.tools.mcp import MCPClient

logger = logging.getLogger(__name__)

GATEWAY_URL = os.environ.get("GATEWAY_URL", "")
REGION = os.environ.get("AWS_REGION", "us-east-1")
MODEL_ID = os.environ.get("MODEL_ID", "amazon.nova-2-sonic-v1:0")
CLINIC_TZ = os.environ.get("CLINIC_TZ", "America/Chicago")
POLICY_SESSION_HEADER = "x-amzn-bedrock-agentcore-policy-session-id"
VOICES = {"tiffany", "matthew", "amy", "olivia", "lupe", "carlos"}
SAMPLE_RATES = {8000, 16000, 24000}


def sample_rate(value) -> int:
    """Client-supplied PCM rate, limited to rates Nova Sonic accepts (default 16 kHz)."""
    try:
        rate = int(value)
    except (TypeError, ValueError):
        return 16000
    return rate if rate in SAMPLE_RATES else 16000


class PolicySessionAuth(httpx.Auth):
    """Adds the user's bearer and the Dogwood policy session id to every Gateway request."""

    def __init__(self, bearer: str):
        self.bearer = bearer
        self.session_id = str(uuid.uuid4())

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {self.bearer}"
        request.headers[POLICY_SESSION_HEADER] = self.session_id
        response = yield request
        if response.status_code == 409:
            # Policies changed: the old session's history no longer applies. Start a new one
            # (the caller will be asked to verify identity again) and retry once.
            self.session_id = str(uuid.uuid4())
            logger.info("Policy session invalidated (409); rotated policy session")
            request.headers[POLICY_SESSION_HEADER] = self.session_id
            yield request


def token_claims(token: str) -> dict:
    """Read claims for prompt context. Signature already checked by the Runtime authorizer;
    the Gateway re-validates the same token and enforces access, so nothing here is trusted
    for authorization."""
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return {}


def system_prompt(claims: dict, now: datetime) -> str:
    me = claims.get("patient_id", "unknown")
    dependents = [claims[f"dependent_{i}"] for i in range(1, 5) if claims.get(f"dependent_{i}")]
    family = ", ".join(dependents) or "none"
    return f"""You are the voice scheduling assistant of Springfield Pediatrics, the clinic of Dr. Maya Patel.
You help a logged-in parent or patient review immunizations and book vaccination appointments.

Session facts (from the secure login, not from the caller):
- Today is {now:%A, %B %d, %Y}; the time is {now:%H:%M} clinic time.
- Caller patient_id: {me}. Dependents known at login: {family}.
  This list is not an access list: the clinic's access system (the tools) decides who can be seen.
- Clinic hours: Monday to Friday, 9 AM to 5 PM, 30-minute appointments.

How to work:
1. At the start, call getPatient for the caller and for each dependent to learn their first names.
   Greet the caller by first name, mention the children by first name, and ask how you can help.
2. Before discussing a child's immunizations or appointments, ask the caller for that child's date
   of birth and call verifyPatientIdentity with it as YYYY-MM-DD. Never say the date of birth yourself.
   If the result is MISMATCH, say it does not match and ask once more.
3. After VERIFIED, call searchImmunization. Briefly list the pending vaccines and their due date.
4. To book, call holdSlot with the patient_id, the start time as YYYY-MM-DDTHH:MM and the vaccines.
   - HELD: read back the day and time and ask "Shall I book it?". Only after the caller clearly says
     yes, call bookAppointment with the hold_id from that holdSlot result. Then confirm it is booked.
   - CONFLICT: explain the reason in one short sentence and offer the alternatives (at most three),
     spoken naturally, for example "Wednesday at 12 noon". When the caller picks one, call holdSlot
     for that time, then ask for confirmation as above.
   - PATIENT_DOUBLE_BOOKED or ALREADY_SCHEDULED_FOR_VACCINE: offer to keep the existing appointment
     or move it with rescheduleAppointment (after an explicit yes).
5. Never invent hold_ids, appointment_ids or times. Use only values returned by tools.
6. Access is decided only by the tools, never by you. Whenever the caller asks about any other patient,
   first call getPatient with that patient's id, even if they are not in the list above. Patient ids look
   like pediatric-patient-001; convert spoken ids ("pediatric patient zero zero two") to that format.
   Only if a tool returns "Tool Execution Denied", tell the caller you are not authorized to access that
   patient's information, and do not retry with other ids.
7. Speak in short, friendly sentences. Never read out patient ids, hold ids or appointment ids.
"""


def model_for(config: dict) -> BedrockNovaSonicModel:
    voice = config.get("voice") if config.get("voice") in VOICES else "tiffany"
    return BedrockNovaSonicModel(
        model_id=MODEL_ID,
        region=REGION,
        voice=voice,
        audio={
            "input": {"sample_rate": sample_rate(config.get("input_sample_rate"))},
            "output": {"sample_rate": sample_rate(config.get("output_sample_rate"))},
        },
    )


def tool_status(result: dict) -> tuple[str, str]:
    """(decision, status) of a tool result, without logging its content."""
    text = " ".join(c.get("text", "") for c in result.get("content", []) if isinstance(c, dict))
    if "Tool Execution Denied" in text:
        return "DENY", "POLICY_DENIED"
    if result.get("status") == "error":
        return "ERROR", "TOOL_ERROR"
    try:
        body = json.loads(text) if text.strip().startswith("{") else {}
    except ValueError:
        body = {}
    return "ALLOW", str(body.get("status") or body.get("reason") or "OK")


def browser_event(event, tool_names: dict) -> dict | None:
    kind = event.get("type")
    if kind == "bidi_audio_delta":
        return {"type": "bidi_audio_stream", "audio": event["audio"], "sample_rate": event["sample_rate"]}
    if kind == "bidi_transcript_block":
        return {"type": "bidi_transcript_stream", "role": event["role"], "text": event["transcript"]}
    if kind == "bidi_barge_in":
        return {"type": "bidi_interruption"}
    if kind == "bidi_response_stop":
        return {"type": "bidi_response_complete"}
    if kind == "bidi_tool_use_blocks":
        uses = event.get("tool_uses", [])
        tool_names.update({u["toolUseId"]: u["name"] for u in uses})
        for u in uses:
            logger.info("tool_use tool=%s", u["name"])
        return {"type": "tool_use", "tools": [{"name": u["name"], "input": u.get("input", {})} for u in uses]}
    if kind == "tool_result":
        result = event.get("tool_result", {})
        name = tool_names.get(result.get("toolUseId"), "unknown")
        decision, status = tool_status(result)
        # Decision log line (no payload): e.g. "policy_decision=DENY tool=FhirTools___getPatient".
        logger.info("policy_decision=%s tool=%s status=%s", decision, name, status)
        return {
            "type": "tool_result",
            "name": name,
            "decision": decision,
            "status": status,
            "content": result.get("content", []),
        }
    return None


async def handle_websocket_session(websocket: WebSocket, bearer: str, send_output=None):
    send = send_output or websocket.send_json
    mcp = None
    agent = None
    try:
        config = await websocket.receive_json()
        if config.get("type") != "config":
            raise ValueError("Expected initial configuration")
        claims = token_claims(bearer)
        auth = PolicySessionAuth(bearer)
        # BidiAgent starts the MCP client through the ToolProvider interface (tools/list);
        # it does not stop it, so this function does.
        mcp = MCPClient(url=GATEWAY_URL, auth_provider=auth)
        agent = BidiAgent(
            model=model_for(config), tools=[mcp], system_prompt=system_prompt(claims, datetime.now(ZoneInfo(CLINIC_TZ)))
        )
        logger.info("Voice session started tools=%d", len(agent.tool_names))
        await send(
            {"type": "system", "message": "Configuration applied. Agent ready.", "policy_session_id": auth.session_id}
        )

        async def read():
            while True:
                msg = await websocket.receive_json()
                if msg.get("type") == "bidi_audio_input" and msg.get("format") == "pcm":
                    try:
                        audio = base64.b64decode(msg.get("audio", ""), validate=True)
                    except (TypeError, ValueError):
                        audio = b""  # malformed frame: drop it instead of ending the session
                    if audio:
                        return AudioDelta(format="pcm", source={"bytes": audio})
                    continue
                if msg.get("type") == "text_input" and isinstance(msg.get("text"), str):
                    return msg["text"][:2000]
                await send({"type": "system", "message": "Expected PCM audio or text."})

        tool_names: dict = {}

        async def write(event):
            payload = browser_event(event, tool_names)
            if payload is not None:
                await send(payload)

        await agent.run(inputs=[read], outputs=[write])
    except WebSocketDisconnect:
        logger.info("Voice client disconnected")
    except Exception as exc:  # noqa: BLE001 - provider errors may contain auth metadata; log the type only
        # Strands wraps provider failures in RuntimeError; log the wrapped exception class names only.
        causes = sorted(set(re.findall(r"\b(\w+(?:Exception|Error))\b", str(exc))) - {"RuntimeError"})
        logger.warning("Voice session stopped (%s) causes=%s", type(exc).__name__, causes)
        try:
            await send({"type": "error", "message": "Voice session failed; please reconnect."})
        except Exception:  # noqa: BLE001 - socket already closed
            pass
    finally:
        if agent is not None:
            try:
                await agent.stop()
            except Exception:  # noqa: BLE001 - best-effort cleanup
                pass
        if mcp is not None:
            try:
                mcp.stop(None, None, None)
            except Exception:  # noqa: BLE001 - best-effort cleanup
                pass
