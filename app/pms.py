"""Practice management system (PMS) layer.

LocalPMS keeps appointments in our own database. To connect a real system
(Cliniko, Practo, custom SQL), write a class with the same public methods.
"""
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

LOCK_SECONDS = 300


class BookingError(Exception):
    """A booking request that cannot be completed."""


def to_ascii_digits(text):
    return text.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"))


def clean_national_id(value):
    cleaned = re.sub(r"[\s\-]", "", to_ascii_digits(value or ""))
    return cleaned if re.fullmatch(r"\d{9,15}", cleaned) else None


def clean_phone(value):
    cleaned = re.sub(r"[\s\-()]", "", to_ascii_digits(value or ""))
    return cleaned if re.fullmatch(r"\+?\d{8,15}", cleaned) else None


class LocalPMS:
    def __init__(self, db, locks, clinic, id_secret, now=None):
        self.db, self.locks, self.clinic = db, locks, clinic
        self.id_secret = id_secret.encode()
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.doctors = {d["id"]: d for d in clinic["doctors"]}
        self.branches = {b["id"]: b for b in clinic["branches"]}

    def local_time(self, branch_id, start_utc):
        zone = ZoneInfo(self.branches[branch_id]["timezone"])
        return datetime.fromisoformat(start_utc).astimezone(zone)

    def _day_slots(self, doctor, day):
        schedule = self.clinic["schedule"]
        if day.weekday() in schedule["closed_weekdays"]:
            return
        zone = ZoneInfo(self.branches[doctor["branch"]]["timezone"])
        current = datetime(day.year, day.month, day.day, schedule["start_hour"], tzinfo=zone)
        end = current.replace(hour=schedule["end_hour"])
        while current < end:
            yield current
            current += timedelta(minutes=schedule["slot_minutes"])

    def _all_slots(self, doctor):
        zone = ZoneInfo(self.branches[doctor["branch"]]["timezone"])
        today = self.now().astimezone(zone).date()
        earliest = self.now() + timedelta(minutes=30)
        for offset in range(self.clinic["schedule"]["days_ahead"] + 1):
            for slot in self._day_slots(doctor, today + timedelta(days=offset)):
                if slot > earliest:
                    yield slot

    def slots(self, specialty_id, branch_id, limit=6, owner=None):
        taken = {(r["doctor_id"], r["start_utc"]) for r in self.db.all(
            "SELECT doctor_id, start_utc FROM appointments WHERE status != 'cancelled'")}
        found = []
        for doctor in self.clinic["doctors"]:
            if doctor["specialty"] != specialty_id or doctor["branch"] != branch_id:
                continue
            count = 0
            for local in self._all_slots(doctor):
                start = local.astimezone(timezone.utc).isoformat()
                slot_id = f"{doctor['id']}|{start}"
                if (doctor["id"], start) in taken or self.locks.owner("slot:" + slot_id) not in (None, owner):
                    continue
                found.append({"slot_id": slot_id, "doctor_id": doctor["id"], "doctor": doctor["name"],
                              "branch_id": branch_id, "start_utc": start,
                              "start_local": local.isoformat()})
                count += 1
                if count >= limit:
                    break
        return sorted(found, key=lambda s: s["start_utc"])[:limit]

    def _parse_slot(self, slot_id):
        """Return (doctor, start_utc) only for a real, future, bookable slot."""
        doctor_id, _, start = str(slot_id).partition("|")
        doctor = self.doctors.get(doctor_id)
        if doctor:
            for local in self._all_slots(doctor):
                if local.astimezone(timezone.utc).isoformat() == start:
                    return doctor, start
        raise BookingError("This time slot is not available")

    def reserve(self, slot_id, owner):
        doctor, start = self._parse_slot(slot_id)
        if self.db.one("SELECT 1 FROM appointments WHERE doctor_id=? AND start_utc=? AND status!='cancelled'",
                       (doctor["id"], start)):
            raise BookingError("This time slot is already booked")
        if not self.locks.acquire("slot:" + slot_id, owner, LOCK_SECONDS):
            raise BookingError("Another patient is booking this slot")
        return {"slot_id": slot_id, "expires_in": LOCK_SECONDS}

    def book(self, slot_id, owner, name, phone, national_id, channel="web", language="en"):
        doctor, start = self._parse_slot(slot_id)
        name = " ".join((name or "").split())
        phone, national_id = clean_phone(phone), clean_national_id(national_id)
        if not 2 <= len(name) <= 80:
            raise BookingError("Please give a valid patient name")
        if not phone:
            raise BookingError("Please give a valid phone number")
        if not national_id:
            raise BookingError("Please give a valid National ID / Iqama / Civil ID")
        if not self.locks.acquire("slot:" + slot_id, owner, LOCK_SECONDS):
            raise BookingError("Another patient is booking this slot")
        ref = "CC-" + secrets.token_hex(4).upper()
        digest = hmac.new(self.id_secret, national_id.encode(), hashlib.sha256).hexdigest()
        try:
            self.db.run(
                "INSERT INTO appointments (ref, session_id, doctor_id, branch_id, start_utc, patient_name,"
                " phone, id_hash, id_last4, channel, language, status, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,'booked',?)",
                (ref, owner, doctor["id"], doctor["branch"], start, name, phone, digest,
                 national_id[-4:], channel, language, time.time()))
        except sqlite3.IntegrityError:
            raise BookingError("This time slot is already booked")
        finally:
            self.locks.release("slot:" + slot_id, owner)
        return self.get(ref)

    def get(self, ref):
        return self.db.one(
            "SELECT ref, session_id, doctor_id, branch_id, start_utc, patient_name, phone, id_last4,"
            " channel, language, status FROM appointments WHERE ref=?", (ref,))

    def set_status(self, ref, status):
        if status not in ("booked", "confirmed", "cancelled"):
            raise BookingError("Unknown status")
        if not self.db.run("UPDATE appointments SET status=? WHERE ref=? AND status!='cancelled'", (status, ref)):
            raise BookingError("Appointment not found or already cancelled")
        return self.get(ref)
