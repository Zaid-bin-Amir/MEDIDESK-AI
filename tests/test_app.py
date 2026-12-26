"""Run with:  python -m unittest discover -s tests -v"""
import hashlib
import hmac
import json
import os
import unittest
from datetime import datetime, timedelta, timezone

from app import nlu
from app.config import Settings, load_clinic
from app.db import Database
from app.engine import HANDOFF, Engine
from app.locks import MemoryLocks, RedisLocks
from app.pms import BookingError, LocalPMS
from app.reminders import run_reminders
from app.whatsapp import parse_incoming, valid_signature

NOW = datetime(2027, 1, 3, 3, 0, tzinfo=timezone.utc)  # a Sunday


def build(locks=None):
    settings = Settings(db_path=":memory:", staff_api_key="k" * 20, id_hash_secret="s" * 20,
                        llm_api_key="", alert_webhook="")
    clinic = load_clinic(settings.clinic_file)
    db = Database(":memory:")
    clock = {"now": NOW}
    pms = LocalPMS(db, locks or MemoryLocks(), clinic, settings.id_hash_secret, lambda: clock["now"])
    return Engine(db, pms, clinic, settings), pms, db, clock


def talk(engine, session_id, *lines):
    replies = []
    for line in lines:
        replies = engine.handle(session_id, line)
    return replies


class SafetyTests(unittest.TestCase):
    def test_emergencies(self):
        for text in ["I have chest pain", "pain in my chest", "I can't breathe", "my father is unconscious",
                     "seene mein dard hai", "عندي ألم في الصدر", "ما اقدر اتنفس", "I want to die",
                     "heavy bleeding", "ما أقدر أتنفس", "أُغمي عليه", "I can’t breathe"]:
            self.assertTrue(nlu.is_emergency(text), text)

    def test_normal_messages(self):
        for text in ["I want to book a dentist", "what are your timings", "أبي موعد أسنان"]:
            self.assertFalse(nlu.is_emergency(text), text)

    def test_emergency_interrupts_booking(self):
        engine, *_ = build()
        sid = engine.new_session("web")
        replies = talk(engine, sid, "book dentist", "1", "1", "Ali Khan", "now I have chest pain")
        self.assertIn("998", replies[0]["text"])
        self.assertEqual(engine.session(sid)["state"], HANDOFF)
        self.assertIn("998", engine.handle(sid, "I can't breathe")[0]["text"])


class BookingTests(unittest.TestCase):
    def full_booking(self, engine, sid, first="book dentist"):
        return talk(engine, sid, first, "1", "1", "Ali Khan", "+971501234567", "784199012345671", "yes")

    def test_english_booking_and_privacy(self):
        engine, pms, db, _ = build()
        sid = engine.new_session("web")
        replies = self.full_booking(engine, sid)
        self.assertIn("Booked", replies[0]["text"])
        row = db.one("SELECT * FROM appointments")
        self.assertEqual(row["id_last4"], "5671")
        stored = json.dumps([db.all(f"SELECT * FROM {t}") for t in ("appointments", "sessions", "messages")])
        self.assertNotIn("784199012345671", stored)

    def test_arabic_booking_with_arabic_digits(self):
        engine, _, db, _ = build()
        sid = engine.new_session("whatsapp", "966501234567")
        replies = talk(engine, sid, "أبي موعد أسنان", "٢", "١", "محمد علي", "١٠١٢٣٤٥٦٧٨", "نعم")
        self.assertIn("تم الحجز", replies[0]["text"])
        self.assertEqual(db.one("SELECT branch_id FROM appointments")["branch_id"], "riyadh")

    def test_booked_slot_is_not_offered_again(self):
        engine, pms, *_ = build()
        first = pms.slots("dental", "dubai")[0]["slot_id"]
        self.full_booking(engine, engine.new_session("web"))
        self.assertNotIn(first, [s["slot_id"] for s in pms.slots("dental", "dubai")])
        with self.assertRaises(BookingError):
            pms.book(first, "other", "Sam", "+971500000000", "123456789")

    def test_lock_blocks_second_patient(self):
        _, pms, *_ = build()
        slot = pms.slots("dental", "dubai")[0]["slot_id"]
        pms.reserve(slot, "a")
        with self.assertRaises(BookingError):
            pms.reserve(slot, "b")

    def test_invalid_input(self):
        _, pms, *_ = build()
        slot = pms.slots("dental", "dubai")[0]["slot_id"]
        for bad in [("x|y", "Ali", "+971500000000", "123456789"), (slot, "Ali", "abc", "123456789"),
                    (slot, "Ali", "+971500000000", "12"), (slot, "", "+971500000000", "123456789")]:
            with self.assertRaises(BookingError):
                pms.book(bad[0], "a", *bad[1:])

    def test_no_friday_slots_and_local_hours(self):
        _, pms, *_ = build()
        for slot in pms.slots("dental", "riyadh", limit=200):
            local = datetime.fromisoformat(slot["start_local"])
            self.assertNotEqual(local.weekday(), 4)
            self.assertTrue(9 <= local.hour < 17)
            self.assertEqual(local.utcoffset(), timedelta(hours=3))

    def test_bad_menu_choice_does_not_crash(self):
        engine, *_ = build()
        sid = engine.new_session("web")
        for text in ["book", "99", "²", "dental", "xyz", "1", "0", "-1", "cancel"]:
            self.assertTrue(engine.handle(sid, text), text)


class HandoffTests(unittest.TestCase):
    def test_request_pauses_ai_and_release_resumes(self):
        engine, *_ = build()
        sid = engine.new_session("web")
        engine.handle(sid, "Speak to receptionist")
        self.assertEqual(engine.handle(sid, "hello"), [])
        engine.release(sid)
        self.assertTrue(engine.handle(sid, "hello"))

    def test_two_unclear_messages_hand_off(self):
        engine, *_ = build()
        sid = engine.new_session("web")
        talk(engine, sid, "qqqq zzzz", "wwww")
        self.assertEqual(engine.session(sid)["state"], HANDOFF)


class FakeWhatsApp:
    def __init__(self, ok=True):
        self.ok, self.sent = ok, []

    def send_reminder(self, phone, language, when, ref):
        self.sent.append(ref)
        return self.ok


class ReminderTests(unittest.TestCase):
    def test_timing_retry_and_no_duplicates(self):
        _, pms, db, clock = build()
        slot = pms.slots("dental", "dubai")[0]
        booking = pms.book(slot["slot_id"], "a", "Ali", "+971500000000", "123456789")
        start = datetime.fromisoformat(booking["start_utc"])
        clock["now"] = start - timedelta(hours=23)
        self.assertEqual(run_reminders(db, pms, FakeWhatsApp(ok=False)), [])
        self.assertEqual(run_reminders(db, pms, FakeWhatsApp())[0]["kind"], "24h")
        self.assertEqual(run_reminders(db, pms, FakeWhatsApp()), [])
        clock["now"] = start - timedelta(hours=1)
        self.assertEqual(run_reminders(db, pms, FakeWhatsApp())[0]["kind"], "2h")

    def test_only_owner_can_cancel(self):
        engine, pms, *_ = build()
        slot = pms.slots("dental", "dubai")[0]
        ref = pms.book(slot["slot_id"], "a", "Ali", "+971500000000", "123456789")["ref"]
        stranger = engine.new_session("whatsapp", "971599999999")
        engine.appointment_action(stranger, "cancel", ref)
        self.assertEqual(pms.get(ref)["status"], "booked")
        owner = engine.new_session("whatsapp", "971500000000")
        engine.appointment_action(owner, "reschedule", ref)
        self.assertEqual(pms.get(ref)["status"], "cancelled")
        self.assertEqual(engine.session(owner)["state"], "ASK_SLOT")


class WhatsAppTests(unittest.TestCase):
    def test_signature(self):
        body = b'{"a":1}'
        good = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
        self.assertTrue(valid_signature("secret", body, good))
        self.assertFalse(valid_signature("secret", body, "sha256=00"))
        self.assertFalse(valid_signature("", body, good))

    def test_parse(self):
        payload = {"entry": [{"changes": [{"value": {"messages": [
            {"id": "1", "from": "971", "type": "button",
             "button": {"text": "Confirm", "payload": "confirm:CC-1"}}]}}]}]}
        self.assertEqual(list(parse_incoming(payload)), [("1", "971", "Confirm", "confirm:CC-1")])


@unittest.skipUnless(os.getenv("TEST_REDIS_URL"), "set TEST_REDIS_URL to test Redis")
class RedisTests(unittest.TestCase):
    def test_lock_cycle(self):
        locks = RedisLocks(os.environ["TEST_REDIS_URL"])
        key = f"test:{os.getpid()}"
        self.assertTrue(locks.acquire(key, "a", 30))
        self.assertTrue(locks.acquire(key, "a", 30))
        self.assertFalse(locks.acquire(key, "b", 30))
        locks.release(key, "b")
        self.assertEqual(locks.owner(key), "a")
        locks.release(key, "a")
        self.assertIsNone(locks.owner(key))


if __name__ == "__main__":
    unittest.main()
