#!/usr/bin/env python3
"""Live test helper for the Ultron call assistant (Twilio Voice).

Commands:
  check     Show what is missing for inbound and outbound calls.
  simulate  Send signed fake Twilio webhooks to a running local server to test
            the incoming call, voicemail and transcript flow without a phone.
  call      Place a real outbound call to a saved contact or phone number.

Run it with the project virtualenv:
  .venv/bin/python scripts/test_call_assistant.py check
  .venv/bin/python scripts/test_call_assistant.py simulate
  .venv/bin/python scripts/test_call_assistant.py call mummy \
      --message "I am skipping dinner." --question "Is that okay?"
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

DEFAULT_BASE = os.environ.get("ULTRON_API_URL", "http://127.0.0.1:8000").rstrip("/")


def _load_env() -> None:
    """Load TWILIO_* keys from ~/.openjarvis/cloud-keys.env when unset."""
    home = Path(os.environ.get("OPENJARVIS_CONFIG_DIR") or Path.home() / ".openjarvis")
    try:
        lines = (home / "cloud-keys.env").read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if value.strip() and not os.environ.get(key.strip()):
            os.environ[key.strip()] = value.strip()


def twilio_signature(token: str, url: str, params: dict[str, str]) -> str:
    """Twilio X-Twilio-Signature for a form POST (HMAC-SHA1, base64)."""
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def signed_post(client, base: str, path: str, params: dict[str, str], token: str):
    url = base + path
    headers = {"X-Twilio-Signature": twilio_signature(token, url, params)}
    return client.post(url, data=params, headers=headers)


def command_check() -> int:
    from ultron.server import call_assistant

    info = call_assistant.status()
    print(json.dumps(info, indent=2))
    if info["missing"]:
        print("\nMissing setup:")
        for item in info["missing"]:
            print(f"  - {item}")
    print("\nIn Twilio Console > Phone Numbers > your number > Voice:")
    print(f"  A call comes in: Webhook  {info['voice_webhook']}  (HTTP POST)")
    print(
        "  For outbound calls, set the same base URL in "
        "Settings > Call assistant > Public URL."
    )
    return 0 if info["inbound_ready"] else 1


def command_simulate(base: str) -> int:
    import httpx

    _load_env()
    token = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
    if not token:
        print(
            "Set TWILIO_AUTH_TOKEN first "
            "(environment or ~/.openjarvis/cloud-keys.env)."
        )
        return 1
    headers = {}
    api_key = os.environ.get("OPENJARVIS_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    ok = True
    with httpx.Client(headers=headers, timeout=30) as client:
        try:
            health = client.get(f"{base}/health")
        except httpx.HTTPError as exc:
            print(f"Cannot reach {base}: {exc}")
            print("Start the server first: ultron serve  (or Start Ultron).")
            return 1
        if health.status_code != 200:
            print(f"Server health check failed: HTTP {health.status_code}")
            return 1
        sid = "CATEST" + uuid.uuid4().hex[:16].upper()
        caller = "+15550001111"
        to = os.environ.get("TWILIO_PHONE_NUMBER", "+15550002222")
        steps = [
            (
                "incoming call",
                "/webhooks/twilio/voice",
                {"CallSid": sid, "From": caller, "To": to, "CallStatus": "ringing"},
                "<Gather",
            ),
            (
                "ask for voicemail",
                "/webhooks/twilio/voice/gather",
                {
                    "CallSid": sid,
                    "From": caller,
                    "SpeechResult": "Please take a message",
                },
                "<Record",
            ),
            (
                "voicemail recording",
                "/webhooks/twilio/voice/recording",
                {
                    "CallSid": sid,
                    "From": caller,
                    "RecordingUrl": (
                        "https://api.twilio.com/2010-04-01/Accounts/ACTEST"
                        "/Recordings/RETEST"
                    ),
                },
                "Goodbye",
            ),
            (
                "voicemail transcript",
                "/webhooks/twilio/voice/transcript",
                {
                    "CallSid": sid,
                    "From": caller,
                    "TranscriptionText": "This is a test voicemail.",
                },
                "OK",
            ),
        ]
        for label, path, params, expect in steps:
            resp = signed_post(client, base, path, params, token)
            good = resp.status_code == 200 and expect in resp.text
            ok = ok and good
            print(f"[{'ok' if good else 'FAIL'}] {label}: HTTP {resp.status_code}")
            if resp.status_code == 403:
                print("  The server's TWILIO_AUTH_TOKEN must match this one.")
            elif not good:
                print("  " + resp.text[:400])
        state = client.get(f"{base}/v1/ultron/calls")
        if state.status_code == 200:
            messages = state.json().get("messages", [])
            found = next((m for m in messages if m.get("call_sid") == sid), None)
            good = bool(
                found and found.get("transcription") == "This is a test voicemail."
            )
            ok = ok and good
            print(f"[{'ok' if good else 'FAIL'}] voicemail saved in Settings list")
        else:
            print(f"[warn] could not read /v1/ultron/calls: HTTP {state.status_code}")
        sid2 = "CATEST" + uuid.uuid4().hex[:16].upper()
        signed_post(
            client,
            base,
            "/webhooks/twilio/voice",
            {"CallSid": sid2, "From": caller, "To": to},
            token,
        )
        resp = signed_post(
            client,
            base,
            "/webhooks/twilio/voice/gather",
            {"CallSid": sid2, "From": caller, "SpeechResult": "What time is it?"},
            token,
        )
        replied = "<Gather" in resp.text
        handled = "<Gather" in resp.text or "<Record" in resp.text
        step_ok = resp.status_code == 200 and handled
        ok = ok and step_ok
        print(
            f"[{'ok' if step_ok else 'FAIL'}] answer turn: "
            + ("brain replied" if replied else "fell back to voicemail")
        )
    if ok:
        print("\nSimulation passed.")
    else:
        print("\nSimulation had failures. See notes above.")
    return 0 if ok else 1


def command_call(args) -> int:
    from ultron.server import call_assistant

    _load_env()
    result = call_assistant.call_contact_tool(
        {
            "contact": args.contact,
            "message": args.message,
            "question": args.question,
        }
    )
    print(result)
    saved = call_assistant.recent_messages(1)
    if saved:
        print("\nLast call record:")
        print(json.dumps(saved[0], indent=2, ensure_ascii=False, default=str))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="Show the Twilio setup status.")
    sim = sub.add_parser(
        "simulate", help="Send signed fake Twilio webhooks to a local server."
    )
    sim.add_argument("--base", default=DEFAULT_BASE)
    call = sub.add_parser("call", help="Place a real outbound call.")
    call.add_argument(
        "contact", help="Saved contact name or a phone number like +15551234567"
    )
    call.add_argument("--message", default="This is a test call from Ultron.")
    call.add_argument(
        "--question", default="Is this test working? Please answer yes or no."
    )
    args = parser.parse_args()
    if args.command == "check":
        return command_check()
    if args.command == "simulate":
        return command_simulate(args.base)
    return command_call(args)


if __name__ == "__main__":
    sys.exit(main())
