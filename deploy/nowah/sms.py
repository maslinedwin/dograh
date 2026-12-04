"""Nowah's single-organization Telnyx inbox, authenticated by Dograh."""
import base64
import binascii
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey
from pydantic import BaseModel, Field

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
NUMBER = os.environ["NOWAH_SMS_NUMBER"]
PROFILE = os.environ["NOWAH_SMS_PROFILE"]
ORG = int(os.environ["NOWAH_SMS_ORG"])
CREDS = json.loads(Path(os.environ["NOWAH_SMS_CREDENTIALS"]).read_text())
DATA = os.environ["NOWAH_SMS_DB"]
OUTBOUND = os.environ.get("NOWAH_SMS_OUTBOUND") == "true"
PHONE = re.compile(r"^\+[1-9][0-9]{7,14}$")
STOP = {"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "END", "QUIT", "REVOKE", "OPTOUT"}
START = {"START", "UNSTOP"}

with sqlite3.connect(DATA) as db:
    db.executescript("""
      PRAGMA journal_mode=WAL;
      CREATE TABLE IF NOT EXISTS sms (
        id TEXT PRIMARY KEY, provider_id TEXT UNIQUE, peer TEXT NOT NULL,
        direction TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL,
        created TEXT NOT NULL, status_at TEXT NOT NULL
      );
      CREATE INDEX IF NOT EXISTS sms_peer ON sms(peer, created);
      CREATE TABLE IF NOT EXISTS consent (
        peer TEXT PRIMARY KEY, blocked INTEGER NOT NULL, event_at TEXT NOT NULL
      );
    """)


@contextmanager
def database():
    db = sqlite3.connect(DATA, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


async def require_member(authorization: Annotated[str | None, Header()] = None):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Sign in to Dograh")
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(
                "http://api:8000/api/v1/auth/me",
                headers={"Authorization": authorization},
            )
    except httpx.RequestError:
        raise HTTPException(503, "Dograh sign-in is unavailable")
    if response.status_code != 200:
        raise HTTPException(401, "Sign in to Dograh")
    if response.json().get("organization_id") != ORG:
        raise HTTPException(403, "This inbox belongs to the Nowah organization")


@app.middleware("http")
async def disable_cache(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/sms-api/inbox", dependencies=[Depends(require_member)])
def inbox(peer: str | None = None, before: str | None = None, before_id: str | None = None):
    with database() as db:
        threads = db.execute("""
          SELECT peer, body, created, direction, status FROM (
            SELECT *, row_number() OVER (PARTITION BY peer ORDER BY created DESC, id DESC) AS latest
            FROM sms
          ) WHERE latest=1 ORDER BY created DESC, id DESC LIMIT 100
        """).fetchall()
        if peer is None and threads:
            peer = threads[0]["peer"]
        messages = db.execute("""
          SELECT id, direction, body, status, created FROM sms
          WHERE peer=? AND (? IS NULL OR (created, id) < (?, ?))
          ORDER BY created DESC, id DESC LIMIT 101
        """, (peer, before, before, before_id or "")).fetchall()
        consent = db.execute("SELECT blocked FROM consent WHERE peer=?", (peer,)).fetchone()
    return {
        "number": NUMBER, "outbound": OUTBOUND, "peer": peer,
        "blocked": bool(consent and consent["blocked"]),
        "threads": [dict(row) for row in threads],
        "messages": [dict(row) for row in reversed(messages[:100])],
        "has_older": len(messages) > 100,
    }


def timestamp(value: str):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()


@app.post("/sms-api/telnyx")
async def webhook(request: Request):
    raw = await request.body()
    try:
        sent_at = request.headers["telnyx-timestamp"]
        if abs(time.time() - int(sent_at)) > 300:
            raise ValueError("Timestamp outside acceptance window")
        signature = base64.b64decode(request.headers["telnyx-signature-ed25519"], validate=True)
        key = VerifyKey(base64.b64decode(CREDS["webhook_public_key"], validate=True))
        key.verify(sent_at.encode() + b"|" + raw, signature)
    except (KeyError, ValueError, binascii.Error, BadSignatureError):
        raise HTTPException(401, "Invalid Telnyx signature")
    try:
        event = json.loads(raw)["data"]
        payload = event["payload"]
        event_type = event["event_type"]
        if payload.get("messaging_profile_id") != PROFILE:
            return {"accepted": False}
        provider_id = str(UUID(payload["id"]))
        occurred = timestamp(event["occurred_at"])
        sender = payload["from"]["phone_number"]
        recipients = payload["to"]
        if event_type == "message.received" and any(r["phone_number"] == NUMBER for r in recipients):
            peer = sender
            if not PHONE.fullmatch(peer):
                return {"accepted": False}
            direction = "inbound"
            status = "received"
        elif event_type in {"message.sent", "message.finalized"} and sender == NUMBER and len(recipients) == 1:
            peer = recipients[0]["phone_number"]
            direction = "outbound"
            status = recipients[0].get("status") or "sent"
        else:
            return {"accepted": False}
        body = payload.get("text") or ("[Media message]" if payload.get("media") else "")
    except (KeyError, ValueError, TypeError, AttributeError):
        raise HTTPException(422, "Invalid Telnyx message event")

    with database() as db:
        db.execute("""
          INSERT INTO sms VALUES (?, ?, ?, ?, ?, ?, ?, ?)
          ON CONFLICT(provider_id) DO UPDATE SET status=excluded.status, status_at=excluded.status_at
          WHERE excluded.status_at >= sms.status_at
        """, (provider_id, provider_id, peer, direction, body, status, occurred, occurred))
        keyword = body.strip().upper()
        if direction == "inbound" and keyword in STOP | START:
            db.execute("""
              INSERT INTO consent VALUES (?, ?, ?)
              ON CONFLICT(peer) DO UPDATE SET blocked=excluded.blocked, event_at=excluded.event_at
              WHERE excluded.event_at > consent.event_at
            """, (peer, int(keyword in STOP), occurred))
    return {"accepted": True}


class SendText(BaseModel):
    peer: str = Field(pattern=PHONE.pattern)
    body: str = Field(min_length=1, max_length=1600)
    request_id: UUID


@app.post("/sms-api/send", dependencies=[Depends(require_member)])
async def send(message: SendText):
    if not OUTBOUND:
        raise HTTPException(409, "Outbound SMS is awaiting Telnyx 10DLC activation")
    body = message.body.strip()
    peer = message.peer
    identity = str(message.request_id)
    if not body or peer == NUMBER:
        raise HTTPException(422, "Enter a recipient and message")
    now = datetime.now(timezone.utc).isoformat()
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT peer, body, status FROM sms WHERE id=?", (identity,)).fetchone()
        if existing:
            if existing["peer"] != peer or existing["body"] != body:
                raise HTTPException(409, "This send attempt belongs to a different message")
            return {"status": existing["status"]}
        consent = db.execute("SELECT blocked FROM consent WHERE peer=?", (peer,)).fetchone()
        if consent and consent["blocked"]:
            raise HTTPException(409, "This recipient opted out of texts")
        db.execute("INSERT INTO sms VALUES (?, NULL, ?, 'outbound', ?, 'sending', ?, ?)", (identity, peer, body, now, now))

    status = "unknown"
    provider_id = None
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            result = await client.post(
                "https://api.telnyx.com/v2/messages",
                headers={"Authorization": "Bearer " + CREDS["api_key"]},
                json={"from": NUMBER, "to": peer, "text": body, "use_profile_webhooks": True},
            )
        if result.is_success:
            provider_id = str(UUID(result.json()["data"]["id"]))
            status = "queued"
        elif 400 <= result.status_code < 500:
            status = "rejected"
    except (httpx.RequestError, KeyError, ValueError):
        pass

    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        callback = db.execute("SELECT status, status_at FROM sms WHERE provider_id=?", (provider_id,)).fetchone()
        if callback:
            status = callback["status"]
            now = callback["status_at"]
            db.execute("DELETE FROM sms WHERE provider_id=?", (provider_id,))
        db.execute("UPDATE sms SET provider_id=?, status=?, status_at=? WHERE id=?", (provider_id, status, now, identity))
    return {"status": status}
