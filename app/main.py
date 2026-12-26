"""HTTP API. Runs on FastAPI (Docker); plain Starlette works too."""
import hmac
import json
import logging
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .config import ROOT, Settings, load_clinic
from .db import Database
from .engine import Engine
from .locks import make_locks
from .pms import BookingError, LocalPMS
from .reminders import run_reminders
from .whatsapp import WhatsAppClient, parse_incoming, valid_signature

try:
    from fastapi import FastAPI as Application
except ImportError:  # pragma: no cover - depends on what is installed
    from starlette.applications import Starlette as Application

log = logging.getLogger("codecelix")
STATIC = ROOT / "app" / "static"


class ApiError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def secret_matches(expected, given):
    return bool(expected) and hmac.compare_digest(expected.encode(), (given or "").encode())


def create_app(settings=None, now=None):
    settings = settings or Settings()
    problems = settings.problems()
    if problems:
        raise RuntimeError("Fix .env first: " + "; ".join(problems))
    clinic = load_clinic(settings.clinic_file)
    db = Database(settings.db_path)
    pms = LocalPMS(db, make_locks(settings.redis_url), clinic, settings.id_hash_secret, now)
    engine = Engine(db, pms, clinic, settings)
    whatsapp = WhatsAppClient(settings)
    hits = defaultdict(deque)

    def limit(request, maximum=60):
        """Simple per-address rate limit (requests per minute)."""
        key = request.client.host if request.client else "?"
        queue, cutoff = hits[key], time.time() - 60
        while queue and queue[0] < cutoff:
            queue.popleft()
        if len(queue) >= maximum:
            raise ApiError(429, "Too many requests, please wait a minute")
        queue.append(time.time())

    def staff(request):
        if not secret_matches(settings.staff_api_key, request.headers.get("x-api-key")):
            limit(request, 20)
            raise ApiError(401, "Invalid API key")

    async def read_json(request):
        body = await request.body()
        if len(body) > 100_000:
            raise ApiError(413, "Request is too large")
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            raise ApiError(400, "Body must be valid JSON")
        if not isinstance(data, dict):
            raise ApiError(400, "Body must be a JSON object")
        return data

    def need(data, *names):
        values = []
        for name in names:
            value = data.get(name)
            if not isinstance(value, str) or not value.strip():
                raise ApiError(400, f"'{name}' is required")
            values.append(value.strip())
        return values

    def known_session(session_id):
        session = engine.session(session_id)
        if not session:
            raise ApiError(404, "Session not found")
        return session

    # ---------- public ----------
    async def health(request):
        return JSONResponse({"status": "ok"})

    async def home(request):
        return FileResponse(STATIC / "index.html")

    async def dashboard(request):
        return FileResponse(STATIC / "dashboard.html")

    async def chat_start(request):
        limit(request)
        return JSONResponse({"session_id": engine.new_session("web")})

    async def chat_send(request):
        limit(request)
        session_id, text = need(await read_json(request), "session_id", "text")
        if known_session(session_id)["channel"] != "web":
            raise ApiError(404, "Session not found")
        replies = await run_in_threadpool(engine.handle, session_id, text)
        messages = engine.messages(session_id)
        return JSONResponse({"replies": replies, "last_id": messages[-1]["id"] if messages else 0})

    async def chat_poll(request):
        session_id = request.path_params["session_id"]
        known_session(session_id)
        after = request.query_params.get("after", "0")
        if not after.isdecimal():
            raise ApiError(400, "'after' must be a number")
        staff_only = [m for m in engine.messages(session_id, int(after)) if m["sender"] == "staff"]
        return JSONResponse({"messages": staff_only})

    # ---------- PMS (staff key) ----------
    async def pms_slots(request):
        staff(request)
        specialty, branch = need(dict(request.query_params), "specialty_id", "branch_id")
        return JSONResponse({"slots": pms.slots(specialty, branch, limit=20)})

    async def pms_reserve(request):
        staff(request)
        slot_id, holder = need(await read_json(request), "slot_id", "session_id")
        return JSONResponse(pms.reserve(slot_id, holder))

    async def pms_booking(request):
        staff(request)
        data = await read_json(request)
        slot_id, holder, name, phone, national_id = need(
            data, "slot_id", "session_id", "name", "phone", "national_id")
        booking = pms.book(slot_id, holder, name, phone, national_id, "api",
                           "ar" if data.get("language") == "ar" else "en")
        return JSONResponse(booking, status_code=201)

    # ---------- staff dashboard ----------
    async def staff_sessions(request):
        staff(request)
        rows = db.all("SELECT id, channel, phone, state, data, updated_at FROM sessions"
                      " ORDER BY (state='HUMAN_HANDOFF') DESC, updated_at DESC LIMIT 100")
        for row in rows:
            row["reason"] = json.loads(row.pop("data")).get("reason")
            if row["state"] != "HUMAN_HANDOFF":
                row["reason"] = None
        rows.sort(key=lambda r: r["reason"] != "emergency")
        return JSONResponse({"sessions": rows})

    async def staff_messages(request):
        staff(request)
        session_id = request.path_params["session_id"]
        known_session(session_id)
        return JSONResponse({"messages": engine.messages(session_id)})

    async def staff_reply(request):
        staff(request)
        session_id = request.path_params["session_id"]
        known_session(session_id)
        (text,) = need(await read_json(request), "text")
        session = engine.staff_reply(session_id, text[:2000])
        delivered = True
        if session["channel"] == "whatsapp":
            delivered = await run_in_threadpool(whatsapp.send_reply, session["phone"], {"text": text[:2000]})
        return JSONResponse({"delivered": delivered})

    async def staff_release(request):
        staff(request)
        session_id = request.path_params["session_id"]
        known_session(session_id)
        engine.release(session_id)
        return JSONResponse({"state": "IDLE"})

    async def staff_appointments(request):
        staff(request)
        rows = db.all("SELECT ref, doctor_id, branch_id, start_utc, patient_name, phone, id_last4, channel, status"
                      " FROM appointments WHERE start_utc >= ? ORDER BY start_utc LIMIT 200",
                      (datetime.now(timezone.utc).isoformat(),))
        for row in rows:
            row["start_local"] = f"{pms.local_time(row['branch_id'], row['start_utc']):%d-%m-%Y %H:%M}"
            row["doctor"] = pms.doctors[row["doctor_id"]]["name"]
        return JSONResponse({"appointments": rows})

    async def reminders_run(request):
        staff(request)
        sent = await run_in_threadpool(run_reminders, db, pms, whatsapp)
        return JSONResponse({"sent": sent, "whatsapp_configured": whatsapp.configured})

    # ---------- WhatsApp ----------
    async def whatsapp_verify(request):
        query = request.query_params
        if query.get("hub.mode") == "subscribe" and secret_matches(
                settings.wa_verify_token, query.get("hub.verify_token")):
            return PlainTextResponse(query.get("hub.challenge", ""))
        raise ApiError(403, "Verification failed")

    def process_whatsapp(payload):
        for message_id, phone, text, button in parse_incoming(payload):
            if not message_id or not phone:
                continue
            # Meta retries webhooks, so each message is handled once.
            if not db.run("INSERT OR IGNORE INTO processed_messages VALUES (?,?)", (message_id, time.time())):
                continue
            session_id = engine.new_session("whatsapp", phone, "wa-" + phone)
            action, _, ref = (button or "").partition(":")
            if action in ("confirm", "cancel", "reschedule") and ref:
                replies = engine.appointment_action(session_id, action, ref)
            elif text:
                before = engine.session(session_id)["data"].get("last_ref")
                replies = engine.handle(session_id, button if (button or "").isdecimal() else text)
                after = engine.session(session_id)["data"].get("last_ref")
                if after and after != before:
                    whatsapp.send_location(phone, pms.branches[pms.get(after)["branch_id"]])
            else:
                replies = [{"text": "Please send a text message. / أرسل رسالة نصية من فضلك."}]
            for reply in replies:
                whatsapp.send_reply(phone, reply)

    async def whatsapp_receive(request):
        body = await request.body()
        if not valid_signature(settings.wa_app_secret, body, request.headers.get("x-hub-signature-256")):
            raise ApiError(401, "Bad signature")
        try:
            payload = json.loads(body)
        except ValueError:
            raise ApiError(400, "Body must be valid JSON")
        await run_in_threadpool(process_whatsapp, payload)
        return JSONResponse({"status": "received"})

    # ---------- Voice (Vapi tool calls) ----------
    async def voice_tools(request):
        if not secret_matches(settings.voice_secret, request.headers.get("x-vapi-secret")):
            raise ApiError(401, "Invalid secret")
        message = (await read_json(request)).get("message") or {}
        results = []
        for call in message.get("toolCallList", []):
            function = call.get("function") or call
            name = function.get("name")
            args = function.get("arguments") or function.get("parameters") or {}
            call_id = (message.get("call") or {}).get("id", "voice")
            try:
                if isinstance(args, str):
                    args = json.loads(args)
                if name == "get_slots":
                    result = pms.slots(args.get("specialty_id"), args.get("branch_id"), owner=call_id)
                elif name == "reserve_slot":
                    result = pms.reserve(args.get("slot_id"), call_id)
                elif name == "book_appointment":
                    result = pms.book(args.get("slot_id"), call_id, args.get("name"), args.get("phone"),
                                      args.get("national_id"), "voice",
                                      "ar" if args.get("language") == "ar" else "en")
                elif name == "human_handoff":
                    session_id = engine.new_session("voice", None, "voice-" + str(call_id))
                    engine.staff_reply(session_id, "Caller asked for reception: transfer or call back.")
                    engine.alert("handoff", engine.session(session_id), "voice call")
                    result = "Reception has been alerted"
                else:
                    result = "Unknown tool"
            except (BookingError, ValueError, TypeError, AttributeError) as error:
                result = f"Error: {error}"
            results.append({"toolCallId": call.get("id"), "result": json.dumps(result, ensure_ascii=False)})
        return JSONResponse({"results": results})

    async def on_api_error(request, error):
        return JSONResponse({"error": error.message}, status_code=error.status)

    async def on_booking_error(request, error):
        return JSONResponse({"error": str(error)}, status_code=409)

    routes = [
        Route("/", home), Route("/dashboard", dashboard), Route("/health", health),
        Route("/api/v1/chat/session", chat_start, methods=["POST"]),
        Route("/api/v1/chat/message", chat_send, methods=["POST"]),
        Route("/api/v1/chat/{session_id}/messages", chat_poll),
        Route("/api/v1/pms/slots", pms_slots),
        Route("/api/v1/pms/reserve", pms_reserve, methods=["POST"]),
        Route("/api/v1/pms/booking", pms_booking, methods=["POST"]),
        Route("/api/v1/staff/sessions", staff_sessions),
        Route("/api/v1/staff/sessions/{session_id}/messages", staff_messages),
        Route("/api/v1/staff/sessions/{session_id}/reply", staff_reply, methods=["POST"]),
        Route("/api/v1/staff/sessions/{session_id}/release", staff_release, methods=["POST"]),
        Route("/api/v1/staff/appointments", staff_appointments),
        Route("/api/v1/reminders/run", reminders_run, methods=["POST"]),
        Route("/webhooks/whatsapp", whatsapp_verify),
        Route("/webhooks/whatsapp", whatsapp_receive, methods=["POST"]),
        Route("/webhooks/voice", voice_tools, methods=["POST"]),
        Mount("/static", StaticFiles(directory=STATIC), name="static"),
    ]

    @asynccontextmanager
    async def lifespan(app):
        yield
        db.close()

    middleware = []
    if settings.cors_origins:
        middleware.append(Middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                                     allow_methods=["GET", "POST"], allow_headers=["content-type"]))
    app = Application(routes=routes, middleware=middleware, lifespan=lifespan,
                      exception_handlers={ApiError: on_api_error, BookingError: on_booking_error})
    app.state.db, app.state.engine, app.state.pms = db, engine, pms
    return app
