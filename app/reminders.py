"""Send 24-hour and 2-hour reminders. Safe to call every few minutes."""
from datetime import datetime, timedelta


def run_reminders(db, pms, whatsapp):
    now = pms.now()
    sent = []
    rows = db.all("SELECT ref, branch_id, start_utc, phone, language, reminded_24h, reminded_2h"
                  " FROM appointments WHERE status IN ('booked','confirmed')")
    for row in rows:
        left = datetime.fromisoformat(row["start_utc"]) - now
        if left <= timedelta(0):
            continue
        if left <= timedelta(hours=2) and not row["reminded_2h"]:
            column, kind = "reminded_2h", "2h"
        elif timedelta(hours=2) < left <= timedelta(hours=24) and not row["reminded_24h"]:
            column, kind = "reminded_24h", "24h"
        else:
            continue
        when = f"{pms.local_time(row['branch_id'], row['start_utc']):%d-%m-%Y %H:%M}"
        phone = row["phone"].lstrip("+")
        # Mark as sent only on success, so a failed send is retried next run.
        if whatsapp.send_reminder(phone, row["language"], when, row["ref"]):
            db.run(f"UPDATE appointments SET {column}=1 WHERE ref=?", (row["ref"],))
            sent.append({"ref": row["ref"], "kind": kind})
    return sent
