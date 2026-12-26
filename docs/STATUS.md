# Requirement document (v3.0) ke muqable mein status

| Requirement | Status |
|---|---|
| Web chat, Arabic RTL / English | Bana hai (React). Insurance sirf FAQ hai, verification nahi. Tailwind nahi, sada CSS |
| Booking: slots, 5 min lock, reference | Bana hai, **local demo PMS** ke saath |
| Real PMS (Cliniko / Practo / SQL) | **Nahi.** API access chahiye; `app/pms.py` mein adapter likhna hoga |
| Human handoff, staff dashboard | Bana hai |
| Emergency detection | Keyword rules. Doctor se review zaroori; har jumla pakarne ki guarantee nahi |
| AI triage (LangGraph, multi-agent) | **Nahi.** Sada state machine + optional LLM classifier |
| Khaleeji dialect | Buniyadi keywords. Native speaker se testing zaroori |
| WhatsApp | Code hai. Asli Meta account se test **nahi** hua. Calendar invite nahi |
| 24h / 2h reminders | Logic tested. n8n workflow aur template asli system par test nahi |
| Voice agent | Sirf Vapi webhook. Vapi/Twilio setup aur call testing baaki |
| National ID | Format check; poora number database mein save nahi hota (hash + aakhri 4). Sarkari verification nahi |
| PostgreSQL, Qdrant | **Nahi.** SQLite aur keyword FAQ use hue; Redis slot lock ke liye |
| TLS 1.3, AES-256 at rest | **Nahi.** Deploy par HTTPS proxy aur encrypted disk chahiye |
| PDPL / KSA compliance | **Nahi.** Consent, data retention, delete request aur legal review baaki |
| Staff login | Ek shared API key. Asli user accounts aur audit log baaki |
| Scale | Ek server process (memory rate limit, per-session lock) |
| AWS deployment, benchmarks | **Nahi** |

## Agle qadam

1. Laptop par chalayein aur test karein.
2. Clinic se doctors/timings aur PMS API access lein.
3. Meta verification shuru karein.
4. PostgreSQL, user login, consent screen, HTTPS deployment.
5. Doctor se emergency list aur Arabic messages review karwayein.
