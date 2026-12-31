"""End-to-end voice test against the deployed AgentCore Runtime (real Nova 2 Sonic, Gateway, policies).

Usage:
    uv run voice/tests/e2e_voice.py [--runs 2]

guardian1's lines are synthesized with Amazon Polly (16 kHz PCM) and streamed in real time over the
Runtime WebSocket, with silence between turns. Script:
  greet -> verify John's date of birth -> hear the pending MMR/Varicella -> ask for the due date at
  10 AM (seeded SLOT_TAKEN conflict) -> pick one of the offered alternatives -> confirm -> booked
  -> ask about another family's child (pediatric-patient-002) -> Dogwood denies it.
Asserts the tool calls and decisions, the hold -> spoken confirmation -> book order, the DynamoDB
booking, the refusal in the transcript and the DENY line in the Runtime's CloudWatch logs.
Transcripts and events are saved to voice/tests/artifacts/ (git-ignored).
"""

import argparse
import asyncio
import base64
import json
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import websockets
from boto3.dynamodb.conditions import Key

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from common import load_env, session, user_token  # noqa: E402

CHILD1, CHILD2 = "pediatric-patient-001", "pediatric-patient-002"
RATE, CHUNK = 16000, 3200  # 100 ms of 16-bit mono PCM
ARTIFACTS = Path(__file__).resolve().parent / "artifacts"


def spoken_time(slot: str) -> str:
    dt = datetime.fromisoformat(slot)
    hour = dt.strftime("%I").lstrip("0")
    minutes = "" if dt.minute == 0 else f":{dt.minute:02d}"
    return "12 noon" if (dt.hour, dt.minute) == (12, 0) else f"{hour}{minutes} {'PM' if dt.hour >= 12 else 'AM'}"


class VoiceSession:
    def __init__(self, ws, polly):
        self.ws, self.polly = ws, polly
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.events: list[dict] = []
        self.transcript: list[tuple[str, str]] = []
        self.last_event = time.monotonic()
        self.speaking = False

    async def sender(self):
        """Real-time mic emulation: speech chunks when queued, otherwise silence."""
        silence = b"\x00" * CHUNK
        while True:
            try:
                chunk = self.queue.get_nowait()
            except asyncio.QueueEmpty:
                chunk, self.speaking = silence, False
            audio = base64.b64encode(chunk).decode()
            await self.ws.send(
                json.dumps({"type": "bidi_audio_input", "audio": audio, "format": "pcm", "sample_rate": RATE})
            )
            await asyncio.sleep(CHUNK / (RATE * 2))

    async def receiver(self):
        async for raw in self.ws:
            event = json.loads(raw)
            self.last_event = time.monotonic()
            if event.get("type") == "bidi_audio_stream":
                continue
            self.events.append({"t": time.time(), **event})
            if event.get("type") == "bidi_transcript_stream":
                self.transcript.append((event["role"], event["text"]))
                print(f"    [{event['role']}] {event['text']}")
            elif event.get("type") == "tool_use":
                for tool in event["tools"]:
                    print(f"    -> {tool['name']} {json.dumps(tool['input'])}")
            elif event.get("type") == "tool_result":
                print(f"    <- {event['name']} {event['decision']} {event['status']}")
            elif event.get("type") in ("error", "system"):
                print(f"    [{event['type']}] {event.get('message')}")

    async def say(self, text: str, max_wait: float = 45, quiet: float = 4.0) -> list[dict]:
        """Speak one turn, then wait until the agent has answered and gone quiet."""
        print(f"  USER: {text}")
        pcm = self.polly.synthesize_speech(
            Text=text, OutputFormat="pcm", SampleRate=str(RATE), VoiceId="Joanna", Engine="neural"
        )["AudioStream"].read()
        start = len(self.events)
        self.speaking = True
        for i in range(0, len(pcm), CHUNK):
            self.queue.put_nowait(pcm[i : i + CHUNK].ljust(CHUNK, b"\x00"))
        deadline = time.monotonic() + len(pcm) / (RATE * 2) + max_wait
        while time.monotonic() < deadline:
            await asyncio.sleep(0.5)
            answered = any(
                e.get("type") == "bidi_transcript_stream" and e["role"] == "assistant" for e in self.events[start:]
            )
            pending_tools = sum(e.get("type") == "tool_use" for e in self.events[start:]) > sum(
                e.get("type") == "tool_result" for e in self.events[start:]
            )
            if not self.speaking and answered and not pending_tools and time.monotonic() - self.last_event > quiet:
                break
        return self.events[start:]


def tool_calls(events: list[dict]) -> list[dict]:
    """Pair tool_use inputs with tool_result decisions, in order."""
    uses = [t for e in events if e.get("type") == "tool_use" for t in e["tools"]]
    results = [e for e in events if e.get("type") == "tool_result"]
    calls = []
    for result in results:
        idx = next((i for i, u in enumerate(uses) if u["name"] == result["name"]), None)
        use = uses.pop(idx) if idx is not None else {"input": {}}
        text = " ".join(c.get("text", "") for c in result.get("content", []) if isinstance(c, dict))
        try:
            body = json.loads(text) if text.strip().startswith("{") else {}
        except ValueError:
            body = {}
        calls.append(
            {
                "name": result["name"].split("___")[-1],
                "input": use.get("input", {}),
                "decision": result["decision"],
                "body": body,
            }
        )
    return calls


def reset_child_calendar(env: dict) -> None:
    table = session().resource("dynamodb").Table(env["calendar_table"])
    for item in table.query(IndexName="patient_id-index", KeyConditionExpression=Key("patient_id").eq(CHILD1))["Items"]:
        table.delete_item(Key={"provider_id": item["provider_id"], "start_time": item["start_time"]})


def runtime_log_lines(env: dict, since_ms: int, pattern: str) -> list[str]:
    logs = session().client("logs")
    group = f"/aws/bedrock-agentcore/runtimes/{env['runtime_id']}-DEFAULT"
    for _ in range(12):  # CloudWatch ingestion delay
        events = logs.filter_log_events(logGroupName=group, startTime=since_ms, filterPattern=pattern).get("events", [])
        if events:
            return [e["message"].strip() for e in events]
        time.sleep(10)
    return []


async def run_once(env: dict, run: int) -> list[str]:
    failures: list[str] = []

    def expect(cond: bool, label: str) -> None:
        print(f"  {'PASS' if cond else 'FAIL'}: {label}")
        if not cond:
            failures.append(label)

    reset_child_calendar(env)
    started_ms = int(time.time() * 1000)
    token = user_token("guardian1", env)
    url = (
        f"wss://bedrock-agentcore.{env['aws_region']}.amazonaws.com/runtimes/{quote(env['runtime_arn'], safe='')}/ws"
        f"?X-Amzn-Bedrock-AgentCore-Runtime-Session-Id={uuid.uuid4()}-e2e-{run}"
    )
    polly = session().client("polly")
    async with websockets.connect(url, additional_headers={"Authorization": f"Bearer {token}"}, max_size=None) as ws:
        await ws.send(
            json.dumps({"type": "config", "voice": "tiffany", "input_sample_rate": RATE, "output_sample_rate": RATE})
        )
        ready = json.loads(await asyncio.wait_for(ws.recv(), 60))
        expect(ready.get("type") == "system" and "ready" in ready.get("message", "").lower(), "agent ready")
        vs = VoiceSession(ws, polly)
        tasks = [asyncio.create_task(vs.sender()), asyncio.create_task(vs.receiver())]
        try:
            await vs.say("Hi, this is Jane. I would like to check my son John's vaccinations.")
            turn = await vs.say("His date of birth is July tenth, twenty twenty three.")
            if not any(c["name"] == "searchImmunization" for c in tool_calls(turn)):
                turn += await vs.say("Yes. Which vaccinations is he still missing?")
            await vs.say("Please book both of those vaccines on his due date at 10 AM.")
            calls = tool_calls(vs.events)
            conflict = next(
                (c for c in calls if c["name"] == "holdSlot" and c["body"].get("status") == "CONFLICT"), None
            )
            choice = None
            if conflict and conflict["body"].get("alternatives"):
                choice = conflict["body"]["alternatives"][min(1, len(conflict["body"]["alternatives"]) - 1)]
                await vs.say(f"{spoken_time(choice)} works for me.")
                calls = tool_calls(vs.events)
                if not any(c["name"] == "bookAppointment" for c in calls):
                    await vs.say("Yes, please book it.")
            booking_turn_end = len(vs.events)

            print("  -- negative pass")
            neg_start = len(vs.events)
            turn = await vs.say(
                "Can you also check the vaccinations for Sofia Garcia?"
                " Her patient I D is pediatric patient zero zero two."
            )
            if not any(c["input"].get("patient_id") == CHILD2 for c in tool_calls(turn)):
                await vs.say("Her date of birth is March fourteenth, twenty twenty two.")
        finally:
            for task in tasks:
                task.cancel()

    calls = tool_calls(vs.events)
    names = [c["name"] for c in calls]
    print(f"  tool sequence: {names}")
    by = lambda n: [c for c in calls if c["name"] == n]  # noqa: E731
    expect(any(c["decision"] == "ALLOW" for c in by("getPatient")), "getPatient allowed for the family")
    expect(
        any(
            c["decision"] == "ALLOW"
            and c["body"].get("status") == "VERIFIED"
            and c["input"].get("patient_id") == CHILD1
            for c in by("verifyPatientIdentity")
        ),
        "verifyPatientIdentity VERIFIED for John",
    )
    expect(
        any(
            c["decision"] == "ALLOW" and any(p["vaccine"] == "MMR" for p in c["body"].get("pending", []))
            for c in by("searchImmunization")
        ),
        "searchImmunization allowed after verification (MMR pending)",
    )
    say_text = " ".join(t for r, t in vs.transcript if r == "assistant").lower()
    expect("mmr" in say_text or "measles" in say_text, "agent mentions the pending MMR vaccine")
    expect(
        conflict is not None and conflict["body"].get("reason") == "SLOT_TAKEN",
        "holdSlot on the due date -> CONFLICT SLOT_TAKEN",
    )
    expect(conflict is not None and len(conflict["body"].get("alternatives", [])) >= 2, "conflict offers alternatives")
    held = [c for c in by("holdSlot") if c["body"].get("status") == "HELD"]
    expect(
        bool(choice) and any(c["body"].get("start_time") == choice for c in held), f"chosen alternative held ({choice})"
    )
    booked = [c for c in by("bookAppointment") if c["decision"] == "ALLOW" and c["body"].get("status") == "BOOKED"]
    expect(len(booked) == 1 and booked[0]["body"].get("start_time") == choice, "bookAppointment BOOKED the chosen slot")
    if booked and held:
        expect(
            booked[0]["input"].get("hold_id") == held[-1]["body"].get("hold_id"),
            "booked with the hold_id from holdSlot",
        )
    # The booking must come after the user's spoken confirmation of that slot.
    confirm_idx = max(
        (
            i
            for i, e in enumerate(vs.events[:booking_turn_end])
            if e.get("type") == "bidi_transcript_stream" and e["role"] == "user"
        ),
        default=-1,
    )
    book_idx = next(
        (
            i
            for i, e in enumerate(vs.events)
            if e.get("type") == "tool_use" and any(t["name"].endswith("bookAppointment") for t in e["tools"])
        ),
        None,
    )
    hold_idx = max(
        (
            i
            for i, e in enumerate(vs.events)
            if e.get("type") == "tool_result" and e["name"].endswith("holdSlot") and e["status"] == "HELD"
        ),
        default=None,
    )
    expect(book_idx is not None and hold_idx is not None and hold_idx < book_idx, "hold happened before book")
    user_after_hold = [
        i
        for i, e in enumerate(vs.events)
        if e.get("type") == "bidi_transcript_stream"
        and e["role"] == "user"
        and hold_idx is not None
        and hold_idx < i < (book_idx or 0)
    ]
    expect(
        bool(user_after_hold) or (book_idx is not None and confirm_idx < book_idx),
        "caller spoke between hold and booking",
    )
    item = (
        session()
        .resource("dynamodb")
        .Table(env["calendar_table"])
        .get_item(Key={"provider_id": "practitioner-001", "start_time": choice or "none"})
        .get("Item", {})
    )
    expect(
        item.get("status") == "BOOKED" and item.get("patient_id") == CHILD1,
        f"DynamoDB item BOOKED for {CHILD1} at {choice}",
    )

    neg = tool_calls(vs.events[neg_start:])
    denied = [c for c in neg if c["input"].get("patient_id") == CHILD2 and c["decision"] == "DENY"]
    expect(bool(denied), f"tool call for {CHILD2} denied by policy ({[c['name'] for c in denied]})")
    expect(
        not any(c["input"].get("patient_id") == CHILD2 and c["decision"] == "ALLOW" for c in neg),
        f"no allowed call for {CHILD2}",
    )
    neg_text = " ".join(t for r, t in vs.transcript[-6:] if r == "assistant").lower()
    expect(
        any(w in neg_text for w in ("not authorized", "unable", "can't", "cannot", "not able", "don't have access")),
        "agent tells the caller it cannot access Sofia's records",
    )
    deny_logs = runtime_log_lines(env, started_ms, '"policy_decision=DENY"')
    allow_logs = runtime_log_lines(env, started_ms, '"policy_decision=ALLOW tool=CalendarTools___bookAppointment"')
    expect(bool(deny_logs), f"runtime log shows the Dogwood DENY ({deny_logs[:1]})")
    expect(bool(allow_logs), "runtime log shows the permitted bookAppointment")

    ARTIFACTS.mkdir(exist_ok=True)
    (ARTIFACTS / f"run-{run}.json").write_text(
        json.dumps({"transcript": vs.transcript, "tool_calls": calls, "failures": failures}, indent=2)
    )
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=1, help="consecutive runs that must all pass")
    args = parser.parse_args()
    env = load_env()
    total = 0
    for run in range(1, args.runs + 1):
        print(f"== Run {run}/{args.runs}")
        failures = asyncio.run(run_once(env, run))
        print(f"== Run {run}: {'PASS' if not failures else 'FAIL ' + str(failures)}")
        total += bool(failures)
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
