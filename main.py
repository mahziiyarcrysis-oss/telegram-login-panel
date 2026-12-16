import os
import sqlite3
import csv
import io
import secrets
import requests
from datetime import datetime, timezone
from flask import Flask, request, abort, jsonify

BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ["ADMIN_ID"])
WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]
SITE_URL = os.environ.get("SITE_URL", "https://mahziiyarcrysis-oss.github.io/telegram-login-panel/").strip()

API = f"https://api.telegram.org/bot{BOT_TOKEN}"
DB_PATH = os.environ.get("DB_PATH", "users.db")
app = Flask(__name__)


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                phone TEXT,
                started_at TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                panel_opens INTEGER NOT NULL DEFAULT 0
            )
        """)


def tg(method, payload=None, files=None):
    response = requests.post(f"{API}/{method}", data=payload or {}, files=files, timeout=25)
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(result)
    return result.get("result")


def send_message(chat_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "text": text}
    if reply_markup:
        import json
        payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    return tg("sendMessage", payload)


def main_keyboard():
    return {
        "inline_keyboard": [
            [{"text": "🌐 باز کردن پنل", "callback_data": "open_panel"}],
            [{"text": "📱 ثبت اختیاری شماره تلفن", "callback_data": "share_phone_info"}],
            [{"text": "ℹ️ حریم خصوصی و راهنما", "callback_data": "privacy"}]
        ]
    }


def admin_keyboard():
    return {
        "inline_keyboard": [
            [{"text": "📊 آمار کلی", "callback_data": "admin_stats"}],
            [{"text": "👥 آخرین کاربران", "callback_data": "admin_users"}],
            [{"text": "📥 خروجی CSV کاربران", "callback_data": "admin_export"}]
        ]
    }


def upsert_user(user):
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        conn.execute("""
            INSERT INTO users(user_id, username, first_name, last_name, started_at, last_seen)
            VALUES(?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username=excluded.username,
                first_name=excluded.first_name,
                last_name=excluded.last_name,
                last_seen=excluded.last_seen
        """, (
            user["id"], user.get("username"), user.get("first_name"),
            user.get("last_name"), now, now
        ))


def handle_message(message):
    sender = message.get("from", {})
    chat_id = message.get("chat", {}).get("id")
    if not sender or not chat_id:
        return
    upsert_user(sender)

    contact = message.get("contact")
    if contact:
        if contact.get("user_id") != sender.get("id"):
            send_message(chat_id, "برای حفظ امنیت، فقط شماره‌ای پذیرفته می‌شود که خودتان از حساب تلگرام‌تان به اشتراک بگذارید.")
            return
        with db() as conn:
            conn.execute("UPDATE users SET phone=? WHERE user_id=?", (contact.get("phone_number"), sender["id"]))
        send_message(chat_id, "✅ شماره‌ای که خودتان انتخاب کردید ثبت شد. هر زمان بخواهید می‌توانید با /delete_me اطلاعات ذخیره‌شده را پاک کنید.")
        return

    text = message.get("text", "").strip()
    if text.startswith("/start"):
        send_message(
            chat_id,
            "سلام! 👋\nبه ربات خوش آمدید.\n\n"
            "با شروع گفتگو، شناسه تلگرام، نام نمایشی و نام کاربری شما برای مدیریت همین سرویس ثبت می‌شود. "
            "شماره تلفن شما دریافت نمی‌شود مگر اینکه خودتان دکمه اشتراک‌گذاری شماره را انتخاب کنید.\n\n"
            "برای ادامه از دکمه‌ها استفاده کنید.",
            main_keyboard()
        )
    elif text.startswith("/admin"):
        if sender["id"] != ADMIN_ID:
            send_message(chat_id, "⛔️ این بخش فقط برای مدیر ربات است.")
        else:
            send_message(chat_id, "🛠 پنل مدیریت", admin_keyboard())
    elif text.startswith("/delete_me"):
        with db() as conn:
            conn.execute("DELETE FROM users WHERE user_id=?", (sender["id"],))
        send_message(chat_id, "اطلاعات ثبت‌شده شما از پایگاه داده این ربات حذف شد.")
    elif text.startswith("/help"):
        send_message(chat_id, "راهنما:\n/start شروع\n/admin پنل مدیر\n/delete_me حذف اطلاعات ذخیره‌شده")
    else:
        send_message(chat_id, "برای نمایش امکانات، /start را بزنید.")


def admin_stats(chat_id):
    with db() as conn:
        total = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        phones = conn.execute("SELECT COUNT(*) FROM users WHERE phone IS NOT NULL AND phone != ''").fetchone()[0]
        opens = conn.execute("SELECT COALESCE(SUM(panel_opens),0) FROM users").fetchone()[0]
        today = datetime.now(timezone.utc).date().isoformat()
        new_today = conn.execute("SELECT COUNT(*) FROM users WHERE substr(started_at,1,10)=?", (today,)).fetchone()[0]
    send_message(chat_id,
        "📊 آمار ربات\n\n"
        f"👥 کاربران ثبت‌شده: {total}\n"
        f"🆕 شروع‌های امروز: {new_today}\n"
        f"🌐 دفعات بازکردن پنل: {opens}\n"
        f"📱 شماره‌های اختیاری ثبت‌شده: {phones}"
    )


def admin_users(chat_id):
    with db() as conn:
        rows = conn.execute("""
            SELECT user_id, username, first_name, last_name, phone, started_at, panel_opens
            FROM users ORDER BY last_seen DESC LIMIT 10
        """).fetchall()
    if not rows:
        send_message(chat_id, "هنوز کاربری ثبت نشده است.")
        return
    lines = ["👥 آخرین کاربران:"]
    for r in rows:
        name = " ".join(x for x in [r["first_name"], r["last_name"]] if x) or "بدون نام"
        username = f"@{r['username']}" if r["username"] else "بدون یوزرنیم"
        phone = r["phone"] or "ثبت نشده"
        lines.append(f"\n{name}\n{username}\nID: {r['user_id']}\nتلفن: {phone}\nبازکردن پنل: {r['panel_opens']}")
    send_message(chat_id, "\n".join(lines))


def admin_export(chat_id):
    with db() as conn:
        rows = conn.execute("""
            SELECT user_id, username, first_name, last_name, phone, started_at, last_seen, panel_opens
            FROM users ORDER BY started_at DESC
        """).fetchall()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["telegram_id", "username", "first_name", "last_name", "phone_shared_by_user", "started_at", "last_seen", "panel_opens"])
    for r in rows:
        writer.writerow(list(r))
    data = io.BytesIO(buffer.getvalue().encode("utf-8-sig"))
    data.name = "telegram_users.csv"
    tg("sendDocument", {"chat_id": chat_id, "caption": "📥 خروجی کاربران ثبت‌شده"}, {"document": data})


def handle_callback(callback):
    sender = callback.get("from", {})
    chat_id = callback.get("message", {}).get("chat", {}).get("id")
    data = callback.get("data", "")
    callback_id = callback.get("id")
    tg("answerCallbackQuery", {"callback_query_id": callback_id})

    if data == "open_panel":
        with db() as conn:
            conn.execute("UPDATE users SET panel_opens=panel_opens+1 WHERE user_id=?", (sender["id"],))
        send_message(chat_id, f"🌐 برای باز کردن پنل از این لینک استفاده کنید:\n{SITE_URL}")
    elif data == "share_phone_info":
        keyboard = {
            "keyboard": [[{"text": "📱 اشتراک‌گذاری شماره تلفن من", "request_contact": True}]],
            "resize_keyboard": True,
            "one_time_keyboard": True
        }
        send_message(chat_id,
            "شماره تلفن کاملاً اختیاری است. فقط اگر خودتان دکمه زیر را بزنید، شماره برای ربات ارسال می‌شود.",
            keyboard
        )
    elif data == "privacy":
        send_message(chat_id,
            "🔒 حریم خصوصی\n"
            "• شناسه تلگرام، نام و نام کاربری برای مدیریت سرویس ثبت می‌شود.\n"
            "• شماره تلفن فقط با فشردن دکمه اشتراک‌گذاری توسط خودتان دریافت می‌شود.\n"
            "• با دستور /delete_me می‌توانید اطلاعات ذخیره‌شده را حذف کنید."
        )
    elif data.startswith("admin_"):
        if sender.get("id") != ADMIN_ID:
            send_message(chat_id, "⛔️ دسترسی مجاز نیست.")
        elif data == "admin_stats":
            admin_stats(chat_id)
        elif data == "admin_users":
            admin_users(chat_id)
        elif data == "admin_export":
            admin_export(chat_id)


@app.get("/")
def health():
    return jsonify({"status": "ok", "service": "telegram-bot-webhook"})


@app.post("/webhook/" + WEBHOOK_SECRET)
def webhook():
    if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
        abort(403)
    update = request.get_json(silent=True) or {}
    try:
        if "message" in update:
            handle_message(update["message"])
        elif "callback_query" in update:
            handle_callback(update["callback_query"])
    except Exception as exc:
        app.logger.exception("Update processing failed: %s", exc)
    return "ok", 200


def configure_webhook():
    base = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
    if not base:
        app.logger.warning("RENDER_EXTERNAL_URL is missing; set webhook after deployment.")
        return
    tg("setWebhook", {
        "url": f"{base}/webhook/{WEBHOOK_SECRET}",
        "secret_token": WEBHOOK_SECRET,
        "allowed_updates": '["message","callback_query"]'
    })


init_db()
try:
    configure_webhook()
except Exception:
    app.logger.exception("Could not configure Telegram webhook")
