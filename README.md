# CodeCelix Healthcare AI (MVP, version 0.1)

Yeh **demo / development** version hai. Asli patients ke liye abhi tayyar nahi. Poori list: `docs/STATUS.md`.

## Chalane ka tareeqa (Windows)

1. Zip ko **D drive** mein extract karein (right-click > Extract All > `D:\`).
2. Docker Desktop kholein aur **Engine running** ka intezar karein.
3. PowerShell kholein (Admin zaroori nahi) aur chalayein:

```powershell
cd D:\codecelix-healthcare-ai
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

Pehli dafa internet se download hoga, kuch minute lag sakte hain.

| Cheez | Address |
|---|---|
| Patient chat | http://localhost:8000 |
| Staff dashboard | http://localhost:8000/dashboard (key screen par aati hai) |
| n8n | http://localhost:5678 |

Band karna: `docker compose down`
Tests: `docker compose exec api python -m unittest discover -s tests`
Error aaye: `docker compose logs api`

## Try karein

Chat mein likhein: `book dentist`, `أبي موعد أسنان`, `receptionist`, `I have chest pain`.

## Folder

| Path | Kaam |
|---|---|
| `app/` | backend (API, chat flow, booking, WhatsApp, reminders) |
| `web/` | React source (widget, dashboard); bana hua code `app/static/` mein |
| `data/clinic.json` | doctors, branches, timings, FAQs. Apne clinic ka data yahan likhein, phir `setup.ps1` dobara chalayein |
| `n8n/reminders.json` | n8n mein: Workflows > Import from file, phir Active karein |
| `tests/` | automated tests |

## WhatsApp jorna

1. developers.facebook.com par app banayein, WhatsApp add karein.
2. `.env` mein 4 `WHATSAPP_` values bharein.
3. Meta ko public **HTTPS** address chahiye. Callback URL: `https://AAP-KA-DOMAIN/webhooks/whatsapp`, field `messages` subscribe karein.
4. Reminder template `appointment_reminder` approve karwayein (English `en` aur Arabic `ar`): body mein `{{1}}` = waqt, `{{2}}` = reference; 3 quick reply buttons: Confirm, Reschedule, Cancel.

## Voice (Vapi)

Server URL: `https://AAP-KA-DOMAIN/webhooks/voice`, header `x-vapi-secret` = `VOICE_WEBHOOK_SECRET`.
Tools: `get_slots(specialty_id, branch_id)`, `reserve_slot(slot_id)`, `book_appointment(slot_id, name, phone, national_id, language)`, `human_handoff()`.
Assistant ke prompt mein emergency hidayat zaroor likhein (ambulance number batana).

## Embed karna

```html
<link rel="stylesheet" href="https://AAP-KA-DOMAIN/static/style.css">
<script src="https://AAP-KA-DOMAIN/static/widget.js" data-api="https://AAP-KA-DOMAIN"></script>
```

`.env` ke `CORS_ORIGINS` mein clinic website likhein. Note: style.css page ki styling par bhi asar dalti hai.
