"""WhatsApp Cloud API: signature check, parsing and sending."""
import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request

log = logging.getLogger("codecelix.whatsapp")


def valid_signature(app_secret, body, header):
    if not app_secret or not header:
        return False
    expected = "sha256=" + hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), header.encode())


def parse_incoming(payload):
    """Yield (message_id, phone, text, button_payload) from a webhook body."""
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for message in change.get("value", {}).get("messages", []):
                kind = message.get("type")
                text, button = "", None
                if kind == "text":
                    text = message["text"]["body"]
                elif kind == "button":  # template quick-reply
                    text, button = message["button"].get("text", ""), message["button"].get("payload")
                elif kind == "interactive":
                    reply = message["interactive"].get("button_reply") or message["interactive"].get("list_reply") or {}
                    text, button = reply.get("title", ""), reply.get("id")
                yield message.get("id"), message.get("from"), text, button


class WhatsAppClient:
    def __init__(self, settings):
        self.settings = settings

    @property
    def configured(self):
        return bool(self.settings.wa_token and self.settings.wa_phone_id)

    def _post(self, payload):
        if not self.configured:
            log.info("WhatsApp not configured; message not sent")
            return False
        url = f"https://graph.facebook.com/{self.settings.wa_api_version}/{self.settings.wa_phone_id}/messages"
        request = urllib.request.Request(
            url, data=json.dumps({"messaging_product": "whatsapp", **payload}).encode(),
            headers={"authorization": f"Bearer {self.settings.wa_token}", "content-type": "application/json"})
        try:
            urllib.request.urlopen(request, timeout=15).close()
            return True
        except urllib.error.HTTPError as error:
            log.error("WhatsApp send failed: HTTP %s", error.code)
        except Exception as error:
            log.error("WhatsApp send failed: %s", type(error).__name__)
        return False

    def send_reply(self, phone, reply):
        text, options = reply["text"], reply.get("options") or []
        # Reply buttons allow 3 items of 20 characters; otherwise send a numbered list.
        if 0 < len(options) <= 3 and all(len(o) <= 20 for o in options) and len(text) <= 1024:
            buttons = [{"type": "reply", "reply": {"id": str(i), "title": o}} for i, o in enumerate(options, 1)]
            return self._post({"to": phone, "type": "interactive", "interactive": {
                "type": "button", "body": {"text": text}, "action": {"buttons": buttons}}})
        if options:
            text += "\n" + "\n".join(f"{i}. {o}" for i, o in enumerate(options, 1))
        return self._post({"to": phone, "type": "text", "text": {"body": text}})

    def send_location(self, phone, branch):
        return self._post({"to": phone, "type": "location", "location": {
            "latitude": branch["latitude"], "longitude": branch["longitude"], "name": branch["name"]}})

    def send_reminder(self, phone, language, when, ref):
        """Approved template with body {{1}}=time, {{2}}=ref and 3 quick-reply buttons."""
        components = [{"type": "body", "parameters": [{"type": "text", "text": when},
                                                      {"type": "text", "text": ref}]}]
        for index, action in enumerate(("confirm", "reschedule", "cancel")):
            components.append({"type": "button", "sub_type": "quick_reply", "index": str(index),
                               "parameters": [{"type": "payload", "payload": f"{action}:{ref}"}]})
        return self._post({"to": phone, "type": "template", "template": {
            "name": self.settings.wa_reminder_template, "language": {"code": language},
            "components": components}})
