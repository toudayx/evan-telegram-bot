"""Minimal Telegram auto-reply webhook service (stdlib only).

Env:
  BOT_TOKEN       required, Telegram bot token (set in Render, never in code)
  WEBHOOK_SECRET  required, random string; Telegram echoes it in a header
  PORT            provided by Render
  REPLY_TEXT      optional override for the default auto-reply
  WELCOME_TEXT    optional override for /start
"""
import hmac
import json
import os
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "").strip()
REPLY_TEXT = os.environ.get(
    "REPLY_TEXT",
    "你好，我是 Evan 的助手。消息已收到，有事请留言，Evan 看到会回复你。",
)
WELCOME_TEXT = os.environ.get(
    "WELCOME_TEXT",
    "你好，我是 Evan 的助手。有事请留言，Evan 看到会回复你。",
)


def send_message(chat_id, text):
    if not BOT_TOKEN:
        return
    data = json.dumps({"chat_id": chat_id, "text": text}).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        data=data,
        headers={"Content-Type": "application/json"},
    )
    try:
        urllib.request.urlopen(req, timeout=10).read()
    except Exception:
        pass  # never fail the webhook; Telegram would retry


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/health"):
            self._json(200, {"ok": True, "configured": bool(BOT_TOKEN and WEBHOOK_SECRET)})
        else:
            self._json(404, {"ok": False})

    def do_POST(self):
        if self.path != "/webhook":
            self._json(404, {"ok": False})
            return
        secret = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not WEBHOOK_SECRET or not hmac.compare_digest(secret, WEBHOOK_SECRET):
            self._json(401, {"ok": False})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            update = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            self._json(400, {"ok": False})
            return
        message = update.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        text = (message.get("text") or "").strip()
        if chat_id is not None:
            if text.startswith("/start"):
                send_message(chat_id, WELCOME_TEXT)
            elif text:
                send_message(chat_id, REPLY_TEXT)
        self._json(200, {"ok": True})


def register_webhook():
    """On Render, RENDER_EXTERNAL_URL is set automatically; self-register so
    nobody has to handle the token/secret again after deploy."""
    base = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
    if not (BOT_TOKEN and WEBHOOK_SECRET and base.startswith("https://")):
        return
    data = json.dumps({
        "url": base + "/webhook",
        "secret_token": WEBHOOK_SECRET,
        "allowed_updates": ["message"],
        "drop_pending_updates": True,
    }).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/setWebhook",
        data=data,
        headers={"Content-Type": "application/json"},
    )
    try:
        urllib.request.urlopen(req, timeout=15).read()
    except Exception:
        pass


if __name__ == "__main__":
    threading.Thread(target=register_webhook, daemon=True).start()
    port = int(os.environ.get("PORT", "10000"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
