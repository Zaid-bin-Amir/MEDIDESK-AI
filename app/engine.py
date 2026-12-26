"""Conversation state machine shared by web chat and WhatsApp."""
import json
import logging
import secrets
import threading
import time
import urllib.request
from collections import defaultdict

from . import llm, nlu
from .pms import BookingError, clean_national_id, clean_phone, to_ascii_digits

log = logging.getLogger("codecelix.engine")
HANDOFF = "HUMAN_HANDOFF"
MIN_CONFIDENCE = 0.70

TEXT = {
    "en": {
        "welcome": "Hello, welcome to {clinic}. I can book an appointment, answer questions or connect you to reception.",
        "emergency": "This may be a medical emergency. Call {number} now or go to the nearest emergency room. Do not wait for a reply here. Our staff have been alerted.",
        "handoff": "I am connecting you to our reception team. They will reply here.",
        "specialty": "Which department do you need?",
        "branch": "Which branch?",
        "slot": "Please choose a time (branch local time):",
        "no_slots": "There are no free times right now. Type 'receptionist' to ask our team.",
        "name": "What is the patient's full name?",
        "phone": "What is your phone number, with country code?",
        "national_id": "Please enter your National ID / Iqama / Civil ID number. It is used only to verify this booking.",
        "bad_name": "Please enter a name of 2 to 80 letters.",
        "bad_phone": "That phone number does not look right. Example: +971501234567",
        "bad_id": "That ID does not look right. Please enter digits only (9 to 15).",
        "confirm": "Please check: {summary}\nBook this appointment?",
        "yes": "Yes, book", "no": "No",
        "booked": "Booked. Reference: {ref}\n{summary}",
        "cancelled_flow": "Okay, nothing was booked.",
        "invalid": "Please reply with one of the numbers shown.",
        "unknown": "I am not sure I understood.",
        "book": "Book appointment", "human": "Talk to reception",
        "confirmed": "Thank you, your appointment {ref} is confirmed.",
        "cancelled": "Your appointment {ref} has been cancelled.",
        "reschedule": "Appointment {ref} is cancelled. Let's choose a new time.",
        "not_found": "I could not change that appointment. Reception can help you.",
    },
    "ar": {
        "welcome": "أهلاً بك في {clinic}. أقدر أحجز لك موعد، أجاوب على أسئلتك أو أحولك للاستقبال.",
        "emergency": "قد تكون هذه حالة طارئة. اتصل على {number} الآن أو توجه إلى أقرب طوارئ. لا تنتظر الرد هنا. تم تنبيه فريقنا.",
        "handoff": "سأحولك إلى موظف الاستقبال، وسيرد عليك هنا.",
        "specialty": "أي قسم تحتاج؟",
        "branch": "أي فرع؟",
        "slot": "اختر الوقت المناسب (بتوقيت الفرع):",
        "no_slots": "لا توجد مواعيد متاحة حالياً. اكتب 'موظف' للتواصل مع الفريق.",
        "name": "ما اسم المريض الكامل؟",
        "phone": "ما رقم جوالك مع رمز الدولة؟",
        "national_id": "أدخل رقم الهوية / الإقامة / البطاقة المدنية. يستخدم فقط للتحقق من الحجز.",
        "bad_name": "أدخل اسماً من 2 إلى 80 حرفاً.",
        "bad_phone": "رقم الجوال غير صحيح. مثال: ‎+966501234567",
        "bad_id": "رقم الهوية غير صحيح. أدخل أرقاماً فقط (9 إلى 15).",
        "confirm": "راجع البيانات: {summary}\nهل أؤكد الحجز؟",
        "yes": "نعم، احجز", "no": "لا",
        "booked": "تم الحجز. رقم المرجع: {ref}\n{summary}",
        "cancelled_flow": "حسناً، لم يتم أي حجز.",
        "invalid": "من فضلك اختر رقماً من الأرقام المعروضة.",
        "unknown": "لم أفهم طلبك تماماً.",
        "book": "حجز موعد", "human": "التحدث مع الاستقبال",
        "confirmed": "شكراً، تم تأكيد موعدك {ref}.",
        "cancelled": "تم إلغاء موعدك {ref}.",
        "reschedule": "تم إلغاء الموعد {ref}. لنختر وقتاً جديداً.",
        "not_found": "لم أتمكن من تعديل الموعد. يمكن للاستقبال مساعدتك.",
    },
}


class Engine:
    def __init__(self, db, pms, clinic, settings):
        self.db, self.pms, self.clinic, self.settings = db, pms, clinic, settings
        self._locks = defaultdict(threading.RLock)

    # ---------- session storage ----------
    def new_session(self, channel, phone=None, session_id=None):
        session_id = session_id or secrets.token_urlsafe(24)
        self.db.run("INSERT OR IGNORE INTO sessions VALUES (?,?,?,?,?,?)",
                    (session_id, channel, phone, "IDLE", "{}", time.time()))
        return session_id

    def session(self, session_id):
        row = self.db.one("SELECT * FROM sessions WHERE id=?", (session_id,))
        if row:
            row["data"] = json.loads(row["data"])
        return row

    def _save(self, s):
        self.db.run("UPDATE sessions SET state=?, data=?, phone=?, updated_at=? WHERE id=?",
                    (s["state"], json.dumps(s["data"], ensure_ascii=False), s["phone"], time.time(), s["id"]))

    def log_message(self, session_id, sender, body):
        self.db.run("INSERT INTO messages (session_id, sender, body, created_at) VALUES (?,?,?,?)",
                    (session_id, sender, body, time.time()))

    def messages(self, session_id, after=0):
        return self.db.all("SELECT id, sender, body, created_at FROM messages"
                           " WHERE session_id=? AND id>? ORDER BY id", (session_id, after))

    # ---------- main entry ----------
    def handle(self, session_id, text):
        """Process a patient message. Returns a list of {text, options}."""
        with self._locks[session_id]:
            s = self.session(session_id)
            if not s:
                raise KeyError("Unknown session")
            text = " ".join(str(text).split())[:1000]
            if not text:
                return []
            # The ID number is never written to the chat log.
            logged = "[ID number hidden]" if s["state"] == "ASK_ID" and clean_national_id(text) else text
            self.log_message(session_id, "patient", logged)
            replies = self._route(s, text)
            self._save(s)
            for reply in replies:
                body = reply["text"]
                if reply["options"]:
                    body += "\n" + "\n".join(f"{i}. {o}" for i, o in enumerate(reply["options"], 1))
                self.log_message(session_id, "bot", body)
            return replies

    def _say(self, s, key, options=None, **values):
        lang = s["data"].get("lang", "en")
        return {"text": TEXT[lang][key].format(**values), "options": options or []}

    def _route(self, s, text):
        data = s["data"]
        data["lang"] = nlu.detect_language(text, data.get("lang", "en"))

        # Safety checks come first, in every state, including handoff.
        if nlu.is_emergency(text):
            return self._emergency(s)
        if s["state"] == HANDOFF:
            last = data.get("handoff_at", 0)
            if time.time() - last < self.settings.handoff_timeout_minutes * 60:
                self.alert("patient_message", s, "New message while waiting for staff")
                return []
            s["state"] = "IDLE"
        if nlu.HUMAN.search(text):
            return self._handoff(s, "patient_request")
        if nlu.RESET.match(text):
            s["state"] = "IDLE"
            return [self._say(s, "cancelled_flow"), self._menu(s)]

        step = {"ASK_SPECIALTY": self._pick_specialty, "ASK_BRANCH": self._pick_branch,
                "ASK_SLOT": self._pick_slot, "ASK_NAME": self._take_name, "ASK_PHONE": self._take_phone,
                "ASK_ID": self._take_id, "CONFIRM": self._confirm}.get(s["state"])
        if step:
            return step(s, text)
        return self._idle(s, text)

    def _menu(self, s):
        lang = s["data"]["lang"]
        name = self.clinic["name_ar"] if lang == "ar" else self.clinic["name"]
        s["state"] = "MENU"
        return self._say(s, "welcome", [TEXT[lang]["book"], TEXT[lang]["human"]], clinic=name)

    def _idle(self, s, text):
        lang = s["data"]["lang"]
        choice = to_ascii_digits(text).strip()
        if s["state"] == "MENU" and choice == "2":
            return self._handoff(s, "patient_request")
        specialty = nlu.detect_specialty(text, self.clinic["specialties"])
        if (s["state"] == "MENU" and choice == "1") or nlu.BOOK.search(text):
            return self._start_booking(s, specialty)
        if nlu.GREETING.match(text):
            return [self._menu(s)]
        faq = nlu.detect_faq(text, self.clinic["faqs"])
        if faq:
            return [{"text": faq[lang], "options": []}]
        if specialty:
            return self._start_booking(s, specialty)

        result = llm.classify(text, [x["id"] for x in self.clinic["specialties"]], self.settings)
        if result:
            if result.get("intent") == "emergency":
                return self._emergency(s)
            if result.get("intent") == "human" or result["confidence"] < MIN_CONFIDENCE:
                return self._handoff(s, "low_confidence")
            if result.get("intent") == "book":
                known = {x["id"] for x in self.clinic["specialties"]}
                wanted = result.get("specialty")
                return self._start_booking(s, wanted if wanted in known else None)

        s["data"]["misses"] = s["data"].get("misses", 0) + 1
        if s["data"]["misses"] >= 2:
            return self._handoff(s, "low_confidence")
        return [self._say(s, "unknown"), self._menu(s)]

    # ---------- safety and handoff ----------
    def _emergency(self, s):
        branch = self.pms.branches.get(s["data"].get("branch"))
        numbers = branch["emergency_number"] if branch else " / ".join(
            f"{b['name']}: {b['emergency_number']}" for b in self.clinic["branches"])
        s["state"] = HANDOFF
        s["data"]["handoff_at"] = time.time()
        s["data"]["reason"] = "emergency"
        self.alert("emergency", s, "Possible medical emergency")
        return [self._say(s, "emergency", number=numbers)]

    def _handoff(self, s, reason):
        s["state"] = HANDOFF
        s["data"].update(handoff_at=time.time(), reason=reason, misses=0)
        self.alert("handoff", s, reason)
        return [self._say(s, "handoff")]

    def alert(self, kind, s, detail):
        """Notify front desk. No message text or ID numbers leave the server."""
        log.warning("STAFF ALERT %s session=%s %s", kind, s["id"][:8], detail)
        if not self.settings.alert_webhook:
            return
        payload = json.dumps({"kind": kind, "detail": detail, "session": s["id"],
                              "channel": s["channel"]}).encode()

        def send():
            try:
                request = urllib.request.Request(self.settings.alert_webhook, data=payload,
                                                 headers={"content-type": "application/json"})
                urllib.request.urlopen(request, timeout=10).close()
            except Exception as error:
                log.error("Staff alert webhook failed: %s", type(error).__name__)

        threading.Thread(target=send, daemon=True).start()

    # ---------- booking steps ----------
    def _choose(self, s, text, items):
        number = to_ascii_digits(text).strip()
        if number.isdecimal() and 1 <= int(number) <= len(items):
            return items[int(number) - 1]
        for item in items:
            if text.strip().lower() in (str(item.get("name", "")).lower(), item.get("name_ar", "")):
                return item
        return None

    def _labels(self, s, items):
        return [i["name_ar"] if s["data"]["lang"] == "ar" else i["name"] for i in items]

    def _start_booking(self, s, specialty=None):
        s["data"].pop("slot", None)
        s["data"]["misses"] = 0
        if specialty:
            s["data"]["specialty"] = specialty
            return self._ask_branch(s)
        s["state"] = "ASK_SPECIALTY"
        return [self._say(s, "specialty", self._labels(s, self.clinic["specialties"]))]

    def _ask_branch(self, s):
        s["state"] = "ASK_BRANCH"
        return [self._say(s, "branch", self._labels(s, self.clinic["branches"]))]

    def _pick_specialty(self, s, text):
        item = self._choose(s, text, self.clinic["specialties"])
        specialty = item["id"] if item else nlu.detect_specialty(text, self.clinic["specialties"])
        if not specialty:
            return [self._say(s, "invalid", self._labels(s, self.clinic["specialties"]))]
        s["data"]["specialty"] = specialty
        return self._ask_branch(s)

    def _pick_branch(self, s, text):
        item = self._choose(s, text, self.clinic["branches"])
        if not item:
            return [self._say(s, "invalid", self._labels(s, self.clinic["branches"]))]
        s["data"]["branch"] = item["id"]
        return self._offer_slots(s)

    def _slot_label(self, s, slot):
        local = self.pms.local_time(slot["branch_id"], slot["start_utc"])
        doctor = self.pms.doctors[slot["doctor_id"]]
        name = doctor["name_ar"] if s["data"]["lang"] == "ar" else doctor["name"]
        return f"{local:%d-%m-%Y %H:%M} - {name}"

    def _offer_slots(self, s):
        slots = self.pms.slots(s["data"]["specialty"], s["data"]["branch"], owner=s["id"])
        if not slots:
            s["state"] = "IDLE"
            return [self._say(s, "no_slots")]
        s["data"]["offered"] = slots
        s["state"] = "ASK_SLOT"
        return [self._say(s, "slot", [self._slot_label(s, x) for x in slots])]

    def _pick_slot(self, s, text):
        offered = s["data"].get("offered", [])
        number = to_ascii_digits(text).strip()
        if not (number.isdecimal() and 1 <= int(number) <= len(offered)):
            return [self._say(s, "invalid", [self._slot_label(s, x) for x in offered])]
        slot = offered[int(number) - 1]
        try:
            self.pms.reserve(slot["slot_id"], s["id"])
        except BookingError:
            return self._offer_slots(s)
        s["data"]["slot"] = slot
        s["state"] = "ASK_NAME"
        return [self._say(s, "name")]

    def _take_name(self, s, text):
        if not 2 <= len(text) <= 80 or text.isdecimal():
            return [self._say(s, "bad_name")]
        s["data"]["name"] = text
        if s["phone"]:
            s["state"] = "ASK_ID"
            return [self._say(s, "national_id")]
        s["state"] = "ASK_PHONE"
        return [self._say(s, "phone")]

    def _take_phone(self, s, text):
        phone = clean_phone(text)
        if not phone:
            return [self._say(s, "bad_phone")]
        s["phone"] = phone
        s["state"] = "ASK_ID"
        return [self._say(s, "national_id")]

    def _take_id(self, s, text):
        national_id = clean_national_id(text)
        if not national_id:
            return [self._say(s, "bad_id")]
        # Held in the session only until the patient confirms, then removed.
        s["data"]["national_id"] = national_id
        s["state"] = "CONFIRM"
        summary = f"{s['data']['name']}, {self._slot_label(s, s['data']['slot'])}"
        lang = s["data"]["lang"]
        return [self._say(s, "confirm", [TEXT[lang]["yes"], TEXT[lang]["no"]], summary=summary)]

    def _confirm(self, s, text):
        answer = to_ascii_digits(text).strip().lower()
        if answer in ("2", "no", "n", "لا", TEXT["en"]["no"].lower()):
            self._forget_booking(s)
            return [self._say(s, "cancelled_flow"), self._menu(s)]
        if answer not in ("1", "yes", "y", "نعم", TEXT["en"]["yes"].lower(), TEXT["ar"]["yes"]):
            lang = s["data"]["lang"]
            return [self._say(s, "invalid", [TEXT[lang]["yes"], TEXT[lang]["no"]])]
        d = s["data"]
        try:
            booking = self.pms.book(d["slot"]["slot_id"], s["id"], d["name"], s["phone"],
                                    d["national_id"], s["channel"], d["lang"])
        except BookingError:
            d.pop("national_id", None)
            return self._offer_slots(s)
        summary = f"{d['name']}, {self._slot_label(s, d['slot'])}"
        self._forget_booking(s)
        s["state"] = "IDLE"
        d["last_ref"] = booking["ref"]
        return [self._say(s, "booked", ref=booking["ref"], summary=summary)]

    def _forget_booking(self, s):
        slot = s["data"].pop("slot", None)
        if slot:
            self.pms.locks.release("slot:" + slot["slot_id"], s["id"])
        for key in ("national_id", "offered"):
            s["data"].pop(key, None)

    # ---------- reminder buttons ----------
    def appointment_action(self, session_id, action, ref):
        with self._locks[session_id]:
            s = self.session(session_id)
            booking = self.pms.get(ref)
            s["data"].setdefault("lang", "en")
            if booking:
                s["data"]["lang"] = booking["language"]
            # Only the phone number that owns the appointment may change it.
            owner = booking and booking["phone"].lstrip("+") == (s["phone"] or "").lstrip("+")
            replies = None
            if owner:
                try:
                    if action == "confirm":
                        self.pms.set_status(ref, "confirmed")
                        replies = [self._say(s, "confirmed", ref=ref)]
                    elif action in ("cancel", "reschedule"):
                        self.pms.set_status(ref, "cancelled")
                        if action == "cancel":
                            replies = [self._say(s, "cancelled", ref=ref)]
                        else:
                            doctor = self.pms.doctors[booking["doctor_id"]]
                            s["data"].update(specialty=doctor["specialty"], branch=doctor["branch"])
                            replies = [self._say(s, "reschedule", ref=ref)] + self._offer_slots(s)
                except BookingError:
                    pass
            replies = replies or [self._say(s, "not_found")]
            self._save(s)
            for reply in replies:
                self.log_message(session_id, "bot", reply["text"])
            return replies

    # ---------- staff ----------
    def staff_reply(self, session_id, text):
        with self._locks[session_id]:
            s = self.session(session_id)
            s["state"] = HANDOFF
            s["data"]["handoff_at"] = time.time()
            self._save(s)
            self.log_message(session_id, "staff", text)
            return s

    def release(self, session_id):
        with self._locks[session_id]:
            s = self.session(session_id)
            s["state"] = "IDLE"
            self._save(s)
