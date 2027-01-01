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
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")
HISTORY = {}  # chat_id -> [(role, text), ...], memory only; lost on restart


def gemini_reply(chat_id, text):
    """Smart reply via Gemini free tier; None on any failure (caller falls back)."""
    if not GEMINI_API_KEY:
        return None
    history = HISTORY.get(chat_id, [])
    contents = [
        {"role": role, "parts": [{"text": t}]} for role, t in history
    ] + [{"role": "user", "parts": [{"text": text}]}]
    body = json.dumps({
        "system_instruction": {"parts": [{"text": (
            "你是 Evan 的助手，在 Telegram 里替他回复。中文，简短直接，像朋友聊天。"
            "不知道的事就说不知道，不要编。涉及删除、付款、对外发送等大事，"
            "不要答应执行，让对方等 Evan 本人确认。"
        )}]},
        "contents": contents,
    }).encode()
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
        data=body,
        headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY},
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.load(resp)
        reply = data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception:
        return None
    if not reply:
        return None
    HISTORY[chat_id] = (history + [("user", text), ("model", reply)])[-12:]
    return reply[:3500]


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
                send_message(chat_id, gemini_reply(chat_id, text) or REPLY_TEXT)
        self._json(200, {"ok": True})


def register_webhook():
    """On Render, RENDER_EXTERNAL_URL is set automatically; self-register so
    nobody has to handle the token/secret again after deploy."""
    base = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
    if not base and os.environ.get("RAILWAY_PUBLIC_DOMAIN"):
        base = "https://" + os.environ["RAILWAY_PUBLIC_DOMAIN"].strip().rstrip("/")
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
